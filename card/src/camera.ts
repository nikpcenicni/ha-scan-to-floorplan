/** An orbiting camera that always frames the whole home, before zoom. */
import type { OrbitView, Vec3 } from "./manifest.ts";

const FOV = 24;
const MARGIN = 0.93;
const RAD = Math.PI / 180;
/** From here up, every wall is cut: a flat plan. */
export const PLAN_ELEVATION = 72;
export const MIN_ELEVATION = 18;

const dot = (a: Vec3, b: Vec3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];

export interface Pose {
  azimuth: number;
  elevation: number;
  zoom: number;
}

export class Camera {
  matrix = new Float32Array(16);
  private center: Vec3;
  private corners: Vec3[] = [];
  private radius: number;

  constructor(bounds: [Vec3, Vec3]) {
    const [lo, hi] = bounds;
    this.center = [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2];
    this.radius = Math.hypot(hi[0] - lo[0], hi[2] - lo[2]) / 2;
    for (let i = 0; i < 8; i++) {
      this.corners.push([0, 1, 2].map((axis) => (i >> axis & 1 ? hi : lo)[axis] - this.center[axis]) as Vec3);
    }
  }

  aim({ azimuth, elevation, zoom }: Pose, aspect: number): void {
    const [sa, ca, se, ce] = [Math.sin(azimuth * RAD), Math.cos(azimuth * RAD), Math.sin(elevation * RAD), Math.cos(elevation * RAD)];
    // Worked out directly rather than with a "look at", which fails when looking straight down.
    const back: Vec3 = [sa * ce, se, ca * ce];
    const right: Vec3 = [ca, 0, -sa];
    const up: Vec3 = [-sa * se, ce, -ca * se];
    const ty = Math.tan((FOV / 2) * RAD);
    const tx = ty * aspect;
    // Nearby walls are hidden, so don't leave room for the corner where they meet.
    const corners = this.corners.map((c): Vec3 => {
      const nearness = (c[0] * sa + c[2] * ca) / this.radius;
      const cut = Math.min(1, Math.max(0, (nearness - 0.5) / 0.35));
      return c[1] > 0 ? [c[0], c[1] * (1 - 1.8 * cut), c[2]] : c;
    });
    const seen = corners.map((c): Vec3 => [dot(c, right), dot(c, up), dot(c, back)]);
    const reach = Math.max(...seen.map((c) => Math.abs(c[2])));
    // Centring depends on distance and the reverse, but this settles at once.
    let distance = this.radius / tx;
    let shift = [0, 0];
    for (let i = 0; i < 6; i++) {
      shift = [0, 1].map((axis) => {
        const at = seen.map((c) => c[axis] / (distance - c[2]));
        return ((Math.min(...at) + Math.max(...at)) / 2) * distance;
      });
      distance = Math.max(
        ...seen.map(([x, y, z]) => z + Math.max(Math.abs(x - shift[0]) / tx, Math.abs(y - shift[1]) / ty) / MARGIN),
      );
    }
    const near = Math.max(0.5, distance - reach - 0.5);
    const far = distance + reach + 0.5;
    const t: Vec3 = [-dot(this.center, right) - shift[0], -dot(this.center, up) - shift[1], -dot(this.center, back) - distance];
    const [px, py, pz, pw] = [zoom / tx, zoom / ty, -(far + near) / (far - near), (-2 * far * near) / (far - near)];
    const m = this.matrix;
    for (let i = 0; i < 3; i++) {
      m[i * 4] = right[i] * px;
      m[i * 4 + 1] = up[i] * py;
      m[i * 4 + 2] = back[i] * pz;
      m[i * 4 + 3] = -back[i];
    }
    m[12] = t[0] * px;
    m[13] = t[1] * py;
    m[14] = t[2] * pz + pw;
    m[15] = -t[2];
  }

  /** Fractions from the top left of the canvas. */
  project([x, y, z]: Vec3): [number, number] {
    const m = this.matrix;
    const at = (row: number) => m[row] * x + m[4 + row] * y + m[8 + row] * z + m[12 + row];
    const w = at(3);
    return [(at(0) / w + 1) / 2, (1 - at(1) / w) / 2];
  }
}

/** Walls standing between the camera and a room. */
export function hiddenWalls(walls: OrbitView["walls"], { azimuth, elevation }: Pose): Set<string> {
  const toCamera = [Math.sin(azimuth * RAD), Math.cos(azimuth * RAD)];
  return new Set(
    walls
      .filter(({ normal, rooms }) => {
        const facing = normal[0] * toCamera[0] + normal[1] * toCamera[1] > 0;
        return elevation >= PLAN_ELEVATION || rooms[facing ? 1 : 0];
      })
      .map((w) => w.id),
  );
}
