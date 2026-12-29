/** Converts Home Assistant light states into linear-light RGB multipliers. */

export type RGB = [number, number, number];

export interface EntityState {
  state: string;
  attributes: Record<string, any>;
}

export const srgbToLinear = (v: number): number => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);

const luminance = ([r, g, b]: RGB) => 0.2126 * r + 0.7152 * g + 0.0722 * b;

/** sRGB (0-255) of a black body, after Tanner Helland's fit. */
export function kelvinToRgb(kelvin: number): RGB {
  const t = Math.min(12000, Math.max(1000, kelvin)) / 100;
  const clamp = (v: number) => Math.min(255, Math.max(0, v));
  const r = t <= 66 ? 255 : 329.698727446 * (t - 60) ** -0.1332047592;
  const g = t <= 66 ? 99.4708025861 * Math.log(t) - 161.1195681661 : 288.1221695283 * (t - 60) ** -0.0755148492;
  const b = t >= 66 ? 255 : t <= 19 ? 0 : 138.5177312231 * Math.log(t - 10) - 305.0447927307;
  return [clamp(r), clamp(g), clamp(b)];
}

/** Used when a light reports no colour: a typical warm white bulb. */
const DEFAULT_KELVIN = 2900;

/**
 * True 2700 K light looks orange on screen, because eyes adapt to it in a real room. Halving
 * the shift from white keeps warm and cool lights distinct without the exaggeration.
 */
const ADAPTATION = 0.5;

export function lightColor(entity: EntityState | undefined): RGB {
  if (!entity || entity.state !== "on") return [0, 0, 0];
  const a = entity.attributes;
  const isWhite = a.color_mode === "color_temp" || a.color_mode === "white" || !Array.isArray(a.rgb_color);
  let color: RGB;
  if (isWhite) {
    const kelvin = a.color_temp_kelvin || DEFAULT_KELVIN;
    color = kelvinToRgb(kelvin).map((v) => srgbToLinear(v / 255) ** ADAPTATION) as RGB;
    const l = luminance(color);
    color = color.map((v) => v / l) as RGB;
  } else {
    color = a.rgb_color.map((v: number) => srgbToLinear(v / 255)) as RGB;
    // Hold brightness roughly level between hues, or blue looks switched off. The cap
    // stops saturated colours from swamping the room.
    const gain = Math.min(2.5, luminance(color) > 0 ? luminance(color) ** -0.5 : 0);
    color = color.map((v) => v * gain) as RGB;
  }
  // On/off lights report no brightness. The curve approximates how dimming is perceived.
  const level = ((a.brightness ?? 255) / 255) ** 1.6;
  return color.map((v) => v * level) as RGB;
}

/** 0 at night to 1 by day, easing through twilight. */
export function daylight(elevation: number | undefined): number {
  if (elevation === undefined) return 0;
  const t = Math.min(1, Math.max(0, (elevation + 6) / 21));
  return t * t * (3 - 2 * t);
}
