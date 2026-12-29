import type { RGB } from "./color.ts";
import type { Gpu } from "./gl.ts";
import type { Layer } from "./manifest.ts";

export interface Lighting {
  /** Multiplier for each layer: "night", "day" and every light. */
  gains: Map<string, RGB>;
  exposure: number;
}

/** Fetches a file from the view's folder. */
export interface Files {
  image(name: string): Promise<TexImageSource>;
  bytes(name: string): Promise<ArrayBuffer>;
}

export interface Renderer {
  readonly gpu: Gpu;
  /** Loads everything except the light layers. */
  load(files: Files): Promise<void>;
  setLayer(id: string, image: TexImageSource, layer: Layer): void;
  draw(lighting: Lighting): void;
  /** Where a light is on the canvas, as fractions from the top left. */
  locate(lightId: string): [number, number];
  dispose(): void;
}
