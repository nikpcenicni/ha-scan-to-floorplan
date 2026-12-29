/**
 * Adds up light layers on the GPU, in linear light.
 *
 * Each layer is drawn with additive blending into an off-screen buffer. One draw per light means
 * there is no limit on the number of lights, and a cropped layer costs only what it covers.
 */
import type { RGB } from "./color.ts";
import { QUAD_VS, type Gpu } from "./gl.ts";
import type { Layer } from "./manifest.ts";

const LAYER_FS = `#version 300 es
precision mediump float;
uniform sampler2D image;
uniform vec3 gain;
in vec2 uv;
out vec4 color;
void main() { color = vec4(texture(image, uv).rgb * gain, 1.0); }`;

/** An 8-bit buffer clips at 1, so this much headroom is kept there for highlights. */
const HEADROOM = 4;

export class Mixer {
  private shader;
  private layers = new Map<string, { texture: WebGLTexture; rect: Layer["rect"]; scale: number }>();
  private target?: { texture: WebGLTexture; framebuffer: WebGLFramebuffer; width: number; height: number };

  constructor(private gpu: Gpu, private mipmaps: boolean) {
    this.shader = gpu.program(QUAD_VS, LAYER_FS);
  }

  /** Uploads straight away, so the caller can release each image before loading the next. */
  setLayer(id: string, image: TexImageSource, layer: Pick<Layer, "rect" | "scale">): void {
    this.layers.set(id, { texture: this.gpu.texture(image, "color", this.mipmaps), rect: layer.rect, scale: layer.scale });
  }

  /** Returns the mixed light, and what to multiply it by. Rows run bottom to top. */
  mix(gains: Map<string, RGB>, width: number, height: number): { texture: WebGLTexture; scale: number } {
    const { gl } = this.gpu;
    const target = this.ensureTarget(width, height);
    const headroom = this.gpu.float ? 1 : HEADROOM;
    gl.bindFramebuffer(gl.FRAMEBUFFER, target.framebuffer);
    gl.viewport(0, 0, width, height);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.disable(gl.DEPTH_TEST);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);
    gl.useProgram(this.shader.program);
    gl.activeTexture(gl.TEXTURE0);
    gl.uniform1i(this.shader.uniform("image"), 0);
    for (const [id, gain] of gains) {
      const layer = this.layers.get(id);
      if (!layer || Math.max(...gain) < 1e-4) continue;
      const k = layer.scale / headroom;
      gl.bindTexture(gl.TEXTURE_2D, layer.texture);
      gl.uniform4fv(this.shader.uniform("rect"), layer.rect);
      gl.uniform3f(this.shader.uniform("gain"), gain[0] * k, gain[1] * k, gain[2] * k);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }
    gl.disable(gl.BLEND);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    return { texture: target.texture, scale: headroom };
  }

  dispose(): void {
    this.dropTarget();
    this.layers.clear();
  }

  private dropTarget(): void {
    if (!this.target) return;
    this.gpu.gl.deleteTexture(this.target.texture);
    this.gpu.gl.deleteFramebuffer(this.target.framebuffer);
    this.target = undefined;
  }

  private ensureTarget(width: number, height: number): NonNullable<Mixer["target"]> {
    if (this.target?.width === width && this.target.height === height) return this.target;
    this.dropTarget();
    const { gl } = this.gpu;
    const texture = gl.createTexture()!;
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.texStorage2D(gl.TEXTURE_2D, 1, this.gpu.float ? gl.RGBA16F : gl.SRGB8_ALPHA8, width, height);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    const framebuffer = gl.createFramebuffer()!;
    gl.bindFramebuffer(gl.FRAMEBUFFER, framebuffer);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
    this.target = { texture, framebuffer, width, height };
    if (this.gpu.float && gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE && !gl.isContextLost()) {
      this.gpu.float = false;
      this.dropTarget();
      return this.ensureTarget(width, height);
    }
    return this.target;
  }
}
