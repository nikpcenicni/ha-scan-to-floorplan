/** Drag to turn, pinch to zoom, double-tap to reset, arrow keys for the keyboard. */
import { MIN_ELEVATION, type Pose } from "./camera.ts";

const TURN_MS = 450;
export const PLAN: Pose = { azimuth: 0, elevation: 90, zoom: 1 };

const limit = (p: Pose): Pose => ({
  azimuth: p.azimuth,
  elevation: Math.min(90, Math.max(MIN_ELEVATION, p.elevation)),
  zoom: Math.min(4, Math.max(1, p.zoom)),
});

export class OrbitControls {
  private pointers = new Map<number, { x: number; y: number }>();
  private turn?: { from: Pose; to: Pose; start: number };

  constructor(element: HTMLElement, private pose: Pose, private home: Pose, private changed: (pose: Pose) => void) {
    element.tabIndex = 0;
    element.style.touchAction = "none";
    element.addEventListener("pointerdown", (e) => {
      element.setPointerCapture(e.pointerId);
      this.pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      this.turn = undefined;
    });
    element.addEventListener("pointermove", (e) => this.move(e));
    for (const type of ["pointerup", "pointercancel"] as const) {
      element.addEventListener(type, (e) => this.pointers.delete(e.pointerId));
    }
    element.addEventListener("dblclick", () => this.goTo(this.home));
    // Trackpad pinches arrive as ctrl + wheel. Plain scrolling is left for the dashboard.
    element.addEventListener("wheel", (e) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      this.set({ ...this.pose, zoom: this.pose.zoom * Math.exp(-e.deltaY * 0.01) });
    }, { passive: false });
    element.addEventListener("keydown", (e) => {
      const step = ({ ArrowLeft: [-10, 0], ArrowRight: [10, 0], ArrowUp: [0, 6], ArrowDown: [0, -6] } as Record<string, number[]>)[e.key];
      if (!step) return;
      e.preventDefault();
      this.set({ ...this.pose, azimuth: this.pose.azimuth + step[0], elevation: this.pose.elevation + step[1] });
    });
  }

  get turning(): boolean {
    return !!this.turn;
  }

  goTo(to: Pose): void {
    // Go the short way round.
    const azimuth = this.pose.azimuth + ((((to.azimuth - this.pose.azimuth) % 360) + 540) % 360) - 180;
    this.turn = { from: this.pose, to: { ...to, azimuth }, start: performance.now() };
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) this.turn.start -= TURN_MS;
    this.changed(this.pose);
  }

  /** Call once per frame. */
  tick(now: number): void {
    if (!this.turn) return;
    const { from, to, start } = this.turn;
    const t = Math.min(1, Math.max(0, (now - start) / TURN_MS));
    const k = t * t * (3 - 2 * t);
    this.pose = {
      azimuth: from.azimuth + (to.azimuth - from.azimuth) * k,
      elevation: from.elevation + (to.elevation - from.elevation) * k,
      zoom: from.zoom + (to.zoom - from.zoom) * k,
    };
    if (t === 1) this.turn = undefined;
    this.changed(this.pose);
  }

  private set(pose: Pose): void {
    this.turn = undefined;
    this.pose = limit(pose);
    this.changed(this.pose);
  }

  private move(e: PointerEvent): void {
    const last = this.pointers.get(e.pointerId);
    if (!last) return;
    const now = { x: e.clientX, y: e.clientY };
    const other = [...this.pointers].find(([id]) => id !== e.pointerId)?.[1];
    this.pointers.set(e.pointerId, now);
    if (other) {
      const gap = (p: { x: number; y: number }) => Math.hypot(p.x - other.x, p.y - other.y);
      this.set({ ...this.pose, zoom: (this.pose.zoom * gap(now)) / Math.max(1, gap(last)) });
      return;
    }
    this.set({
      ...this.pose,
      azimuth: this.pose.azimuth - (now.x - last.x) * 0.35,
      elevation: this.pose.elevation + (now.y - last.y) * 0.25,
    });
  }
}
