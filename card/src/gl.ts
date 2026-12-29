/** Small WebGL helpers, and shader code shared by both renderers. */

export const QUAD_VS = `#version 300 es
uniform vec4 rect;
out vec2 uv;
void main() {
  vec2 p = vec2(gl_VertexID & 1, gl_VertexID >> 1);
  uv = p;
  vec2 q = rect.xy + p * rect.zw;
  gl_Position = vec4(q.x * 2.0 - 1.0, 1.0 - q.y * 2.0, 0.0, 1.0);
}`;

/**
 * Tone mapping follows Khronos PBR Neutral, which holds hue and saturation until close to white,
 * but without its darkening of shadows: these scenes are mostly shadow.
 */
export const FINISH = `
vec3 toneMap(vec3 c) {
  float peak = max(c.r, max(c.g, c.b));
  if (peak < 0.7) return c;
  float newPeak = 1.0 - 0.09 / (peak + 0.3 - 0.7);
  c *= newPeak / peak;
  return mix(c, vec3(newPeak), 1.0 - 1.0 / (0.15 * (peak - newPeak) + 1.0));
}
vec3 encode(vec3 c) {
  return mix(c * 12.92, 1.055 * pow(max(c, 0.0031308), vec3(1.0 / 2.4)) - 0.055, step(0.0031308, c));
}
float noise(vec2 p) { return fract(52.9829189 * fract(dot(p, vec2(0.06711056, 0.00583715)))); }
vec3 finish(vec3 c) { return clamp(encode(toneMap(c)) + (noise(gl_FragCoord.xy) - 0.5) / 255.0, 0.0, 1.0); }
`;

export class Gpu {
  readonly gl: WebGL2RenderingContext;
  /** Whether layers can be mixed in 16-bit float rather than 8-bit. */
  float: boolean;
  textureBytes = 0;
  private textures = new Set<WebGLTexture>();
  private programs = new Set<WebGLProgram>();

  constructor(readonly canvas: HTMLCanvasElement, options: { solid: boolean; forceEightBit?: boolean }) {
    const gl = canvas.getContext("webgl2", {
      alpha: true, premultipliedAlpha: true, antialias: options.solid, depth: options.solid,
    });
    if (!gl) throw new Error("This browser does not support WebGL 2");
    this.gl = gl;
    this.float = !options.forceEightBit && !!gl.getExtension("EXT_color_buffer_float");
  }

  program(vs: string, fs: string) {
    const gl = this.gl;
    const program = gl.createProgram()!;
    for (const [type, source] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]] as const) {
      const shader = gl.createShader(type)!;
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      gl.attachShader(program, shader);
      gl.deleteShader(shader);
    }
    gl.bindAttribLocation(program, 0, "position");
    gl.bindAttribLocation(program, 1, "texcoord");
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS) && !gl.isContextLost()) {
      throw new Error(`Shader failed: ${gl.getProgramInfoLog(program)}`);
    }
    this.programs.add(program);
    const found = new Map<string, WebGLUniformLocation | null>();
    const uniform = (name: string) => {
      if (!found.has(name)) found.set(name, gl.getUniformLocation(program, name));
      return found.get(name)!;
    };
    return { program, uniform };
  }

  texture(image: TexImageSource, kind: "color" | "mask", mipmaps = true): WebGLTexture {
    const gl = this.gl;
    const texture = gl.createTexture()!;
    this.textures.add(texture);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE);
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    if (kind === "color") gl.texImage2D(gl.TEXTURE_2D, 0, gl.SRGB8_ALPHA8, gl.RGBA, gl.UNSIGNED_BYTE, image);
    else gl.texImage2D(gl.TEXTURE_2D, 0, gl.R8, gl.RED, gl.UNSIGNED_BYTE, image);
    if (mipmaps) gl.generateMipmap(gl.TEXTURE_2D);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, mipmaps ? gl.LINEAR_MIPMAP_LINEAR : gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    const { width, height } = image as { width: number; height: number };
    this.textureBytes += Math.round(width * height * (kind === "color" ? 4 : 1) * (mipmaps ? 4 / 3 : 1));
    return texture;
  }

  /** Reads one drawn pixel, waiting for the GPU to finish. For measuring and testing. */
  readPixel(x: number, y: number): Uint8Array {
    const { gl } = this;
    const out = new Uint8Array(4);
    gl.readPixels(x, this.canvas.height - 1 - y, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, out);
    return out;
  }

  dispose(): void {
    for (const texture of this.textures) this.gl.deleteTexture(texture);
    for (const program of this.programs) this.gl.deleteProgram(program);
    this.textures.clear();
    this.programs.clear();
    // Browsers allow only a few contexts per page, so give this one back now.
    this.gl.getExtension("WEBGL_lose_context")?.loseContext();
  }
}
