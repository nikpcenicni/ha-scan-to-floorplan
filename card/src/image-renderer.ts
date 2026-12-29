/** Draws a view rendered from one fixed angle. */
import { FINISH, Gpu, QUAD_VS } from "./gl.ts";
import type { ImageView, Layer } from "./manifest.ts";
import { Mixer } from "./mixer.ts";
import type { Files, Lighting, Renderer } from "./renderer.ts";

const OUTPUT_FS = `#version 300 es
precision highp float;
uniform sampler2D sum;
uniform sampler2D mask;
uniform float exposure;
in vec2 uv;
out vec4 color;
${FINISH}
void main() {
  float a = texture(mask, uv).r;
  color = vec4(finish(texture(sum, vec2(uv.x, 1.0 - uv.y)).rgb * exposure / max(a, 0.004)) * a, a);
}`;

export class ImageRenderer implements Renderer {
  readonly gpu: Gpu;
  private mixer: Mixer;
  private output;
  private mask?: WebGLTexture;

  constructor(canvas: HTMLCanvasElement, private view: ImageView, forceEightBit = false) {
    this.gpu = new Gpu(canvas, { solid: false, forceEightBit });
    this.mixer = new Mixer(this.gpu, true);
    this.output = this.gpu.program(QUAD_VS, OUTPUT_FS);
    this.gpu.gl.bindVertexArray(this.gpu.gl.createVertexArray());
  }

  async load(files: Files): Promise<void> {
    this.mask = this.gpu.texture(await files.image(this.view.mask), "mask");
  }

  setLayer(id: string, image: TexImageSource, layer: Layer): void {
    this.mixer.setLayer(id, image, layer);
  }

  draw({ gains, exposure }: Lighting): void {
    const { gl, canvas } = this.gpu;
    if (!this.mask || gl.isContextLost()) return;
    const sum = this.mixer.mix(gains, canvas.width, canvas.height);
    const { program, uniform } = this.output;
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.useProgram(program);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, sum.texture);
    gl.uniform1i(uniform("sum"), 0);
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, this.mask);
    gl.uniform1i(uniform("mask"), 1);
    gl.uniform4f(uniform("rect"), 0, 0, 1, 1);
    gl.uniform1f(uniform("exposure"), exposure * sum.scale);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  }

  locate(lightId: string): [number, number] {
    return this.view.lights[lightId].anchor;
  }

  dispose(): void {
    this.mixer.dispose();
    this.gpu.dispose();
  }
}
