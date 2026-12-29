/** The package written by tools/bake. */

export interface Layer {
  file: string;
  /** Multiply decoded pixels by this to get back to scene brightness. */
  scale: number;
  /** x, y, width, height as fractions of the whole image, from the top left. */
  rect: [number, number, number, number];
  size: [number, number];
}

interface BaseView {
  id: string;
  name: string;
  floor: string;
  path: string;
  night: Layer;
  day: Layer;
}

export interface ImageView extends BaseView {
  type: "image";
  size: [number, number];
  mask: string;
  lights: Record<string, Layer & { anchor: [number, number] }>;
}

export type Vec3 = [number, number, number];
export type FlatKind = "cap" | "edge" | "pane";

/** A run of triangles that is shown, hidden or lit as one. */
export interface Group {
  first: number;
  count: number;
  /** Drawn in a plain colour, without lighting. */
  flat?: FlatKind;
  /** Hidden along with this wall. */
  wall?: string;
  /** Shown only while this other wall is hidden. */
  unless?: string;
  /** Glows with this light. */
  light?: string;
}

export interface OrbitView extends BaseView {
  type: "orbit";
  azimuth: number;
  elevation: number;
  model: { file: string; vertices: number; indices: number };
  bounds: [Vec3, Vec3];
  color: string;
  groups: Group[];
  /** `rooms` says whether there is a room on the side `normal` points to, and on the other. */
  walls: { id: string; normal: [number, number]; rooms: [boolean, boolean] }[];
  flat: Record<FlatKind, { night: Vec3; day: Vec3 }>;
  lights: Record<string, Layer & { position: Vec3 }>;
}

export type View = ImageView | OrbitView;

export interface Manifest {
  schemaVersion: number;
  name: string;
  floors: { id: string; name: string }[];
  lights: { id: string; name: string; entityId?: string }[];
  views: View[];
}

export function checkManifest(value: any): Manifest {
  if (value?.schemaVersion !== 1) throw new Error(`Unsupported floor plan version: ${value?.schemaVersion}`);
  if (!value.views?.length) throw new Error("This floor plan has no rendered views");
  return value;
}
