/**
 * Draws the 3D model as surface colour x mixed light.
 *
 * Light is mixed once when it changes and then reused, so turning the view costs one textured
 * draw however many lights there are.
 */
import type { RGB } from "./color.ts";
import { Camera, hiddenWalls, type Pose } from "./camera.ts";
import { FINISH, Gpu } from "./gl.ts";
import type { Group, Layer, OrbitView } from "./manifest.ts";
import { Mixer } from "./mixer.ts";
import type { Files, Lighting, Renderer } from "./renderer.ts";

const MODEL_VS = `#version 300 es
in vec3 position;
in vec2 texcoord;
uniform mat4 camera;
out vec2 uv;
void main() {
  uv = texcoord;
  gl_Position = camera * vec4(position, 1.0);
}`;

const MODEL_FS = `#version 300 es
precision highp float;
uniform sampler2D surface;
uniform sampler2D light;
uniform float lightScale;
uniform float exposure;
uniform vec3 flatColor;
uniform bool isFlat;
uniform vec3 glow;
uniform float shown;
in vec2 uv;
out vec4 color;
// The backs of furniture against a hidden wall get no light at all; keep them from pure black.
const vec3 FILL = vec3(0.012, 0.014, 0.02);
${FINISH}
void main() {
  // Walls fade by dropping pixels, which needs no sorting.
  if (shown < 1.0 && noise(gl_FragCoord.xy) >= shown) discard;
  vec3 c = isFlat ? flatColor
    : texture(surface, vec2(uv.x, 1.0 - uv.y)).rgb * (texture(light, uv).rgb * lightScale + FILL) + glow;
  color = vec4(finish(c * exposure), 1.0);
}`;

const FADE_MS = 220;
const GLOW = 2.2;

export class OrbitRenderer implements Renderer {
  readonly gpu: Gpu;
  pose: Pose;
  private camera: Camera;
  private mixer: Mixer;
  private shader;
  private surface?: WebGLTexture;
  private lightSize = 0;
  private mixed?: { gains: string; texture: WebGLTexture; scale: number };
  /** How far each wall is shown, 0 to 1. */
  private walls = new Map<string, number>();
  private lastDraw = 0;
  /** True while walls are fading, so more frames are needed. */
  moving = false;

  constructor(canvas: HTMLCanvasElement, private view: OrbitView, forceEightBit = false) {
    this.gpu = new Gpu(canvas, { solid: true, forceEightBit });
    this.mixer = new Mixer(this.gpu, false);
    this.shader = this.gpu.program(MODEL_VS, MODEL_FS);
    this.camera = new Camera(view.bounds);
    this.pose = this.home;
  }

  get home(): Pose {
    return { azimuth: this.view.azimuth, elevation: this.view.elevation, zoom: 1 };
  }

  async load(files: Files): Promise<void> {
    const { gl } = this.gpu;
    const { file, vertices, indices } = this.view.model;
    const data = await files.bytes(file);
    if (data.byteLength !== vertices * 20 + indices * 4) throw new Error("The 3D model file is damaged");
    gl.bindVertexArray(gl.createVertexArray());
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(data, 0, vertices * 5), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 20, 0);
    gl.enableVertexAttribArray(1);
    gl.vertexAttribPointer(1, 2, gl.FLOAT, false, 20, 12);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint32Array(data, vertices * 20, indices), gl.STATIC_DRAW);
    this.surface = this.gpu.texture(await files.image(this.view.color), "color");
    const sharper = gl.getExtension("EXT_texture_filter_anisotropic");
    if (sharper) gl.texParameteri(gl.TEXTURE_2D, sharper.TEXTURE_MAX_ANISOTROPY_EXT, 4);
  }

  setLayer(id: string, image: TexImageSource, layer: Layer): void {
    this.lightSize = layer.size[0];
    this.mixer.setLayer(id, image, layer);
  }

  draw({ gains, exposure }: Lighting): void {
    const { gl, canvas } = this.gpu;
    if (!this.surface || !this.lightSize || gl.isContextLost()) return;
    const key = [...gains].join(";");
    if (this.mixed?.gains !== key) this.mixed = { gains: key, ...this.mixer.mix(gains, this.lightSize, this.lightSize) };

    this.fadeWalls();
    this.camera.aim(this.pose, canvas.width / canvas.height);
    const { program, uniform } = this.shader;
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.clearColor(0, 0, 0, 0);
    gl.enable(gl.DEPTH_TEST);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.useProgram(program);
    gl.uniformMatrix4fv(uniform("camera"), false, this.camera.matrix);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, this.surface);
    gl.uniform1i(uniform("surface"), 0);
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, this.mixed.texture);
    gl.uniform1i(uniform("light"), 1);
    gl.uniform1f(uniform("lightScale"), this.mixed.scale);
    gl.uniform1f(uniform("exposure"), exposure);

    const day = gains.get("day")?.[0] ?? 0;
    for (const group of this.view.groups) {
      const shown = this.shown(group);
      if (shown <= 0) continue;
      gl.uniform1f(uniform("shown"), shown);
      gl.uniform1i(uniform("isFlat"), group.flat ? 1 : 0);
      if (group.flat) {
        const { night, day: lit } = this.view.flat[group.flat];
        gl.uniform3fv(uniform("flatColor"), night.map((n, i) => n + (lit[i] - n) * day));
      }
      const glow: RGB = (group.light && gains.get(group.light)) || [0, 0, 0];
      gl.uniform3f(uniform("glow"), glow[0] * GLOW, glow[1] * GLOW, glow[2] * GLOW);
      gl.drawElements(gl.TRIANGLES, group.count, gl.UNSIGNED_INT, group.first * 4);
    }
  }

  locate(lightId: string): [number, number] {
    return this.camera.project(this.view.lights[lightId].position);
  }

  dispose(): void {
    this.mixer.dispose();
    this.gpu.dispose();
  }

  private shown({ wall, unless }: Group): number {
    const own = wall ? this.walls.get(wall) ?? 1 : 1;
    return unless ? Math.min(own, 1 - (this.walls.get(unless) ?? 1)) : own;
  }

  private fadeWalls(): void {
    const now = performance.now();
    const step = (now - this.lastDraw) / FADE_MS;
    const first = !this.walls.size;
    this.lastDraw = now;
    this.moving = false;
    const hidden = hiddenWalls(this.view.walls, this.pose);
    for (const { id } of this.view.walls) {
      const goal = hidden.has(id) ? 0 : 1;
      const from = this.walls.get(id) ?? goal;
      // After a pause `step` is large, so limit it or the fade would be skipped.
      const move = Math.min(step, 0.15);
      const next = first ? goal : from < goal ? Math.min(goal, from + move) : Math.max(goal, from - move);
      this.walls.set(id, next);
      if (next !== goal) this.moving = true;
    }
  }
}
