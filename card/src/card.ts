import { daylight, lightColor, type EntityState, type RGB } from "./color.ts";
import { checkManifest, type Layer, type Manifest, type View } from "./manifest.ts";
import { ImageRenderer } from "./image-renderer.ts";
import { OrbitControls, PLAN } from "./orbit-controls.ts";
import { OrbitRenderer } from "./orbit-renderer.ts";
import type { Files, Renderer } from "./renderer.ts";

export interface CardConfig {
  type?: string;
  /** Folder holding manifest.json. */
  package: string;
  /** View to open with. Defaults to the first. */
  view?: string;
  /** Light id to entity id, replacing what the package says. */
  entities?: Record<string, string>;
  sun_entity?: string;
  /** Width divided by height of the 3D view. Default 1.5. */
  aspect_ratio?: number;
}

export interface Hass {
  states: Record<string, EntityState | undefined>;
  callService(domain: string, service: string, data: Record<string, unknown>): unknown;
}

const FADE_MS = 350;
const HOLD_MS = 500;
/** Sharper than this is not visible, and costs memory and battery on tablets. */
const MAX_PIXEL_RATIO = 2;
const MAX_WIDTH = 1600;

const STYLE = `
:host { display: block; }
.card { position: relative; overflow: hidden; background: var(--ha-card-background, var(--card-background-color, #14171c));
  border-radius: var(--ha-card-border-radius, 12px); color: var(--primary-text-color, #e8eaed); }
.stage { position: relative; width: 100%; }
canvas { display: block; width: 100%; height: 100%; }
.light { position: absolute; width: 44px; height: 44px; margin: -22px 0 0 -22px; padding: 0; border: 0;
  background: none; cursor: pointer; touch-action: manipulation; -webkit-tap-highlight-color: transparent;
  -webkit-touch-callout: none; user-select: none; -webkit-user-select: none; }
.light::before { content: ""; position: absolute; inset: 15px; border-radius: 50%; box-sizing: border-box;
  border: 2px solid #fff; background: rgba(20, 23, 28, .55); box-shadow: 0 0 0 1px rgba(0, 0, 0, .35); transition: background .3s; }
.light[aria-pressed="true"]::before { background: var(--glow, #ffd9a0); }
.light:focus-visible { outline: 2px solid var(--primary-color, #4da3ff); outline-offset: -4px; border-radius: 50%; }
.light.unavailable { opacity: .45; }
.views { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 4px; padding: 8px; }
.views:empty { display: none; }
canvas:focus-visible { outline: 2px solid var(--primary-color, #4da3ff); outline-offset: -2px; }
.views button { min-height: 44px; padding: 0 14px; border: 0; border-radius: 8px; font: inherit; color: inherit; background: rgba(127, 140, 145, .18); cursor: pointer; }
.views button[aria-pressed="true"] { background: var(--primary-color, #2f6fb0); color: var(--text-primary-color, #fff); }
.message { padding: 24px; }
.message:empty { display: none; }
`;

async function loadImage(url: string): Promise<HTMLImageElement> {
  const image = new Image();
  image.src = url;
  try {
    await image.decode();
  } catch {
    throw new Error(`Could not load ${url.slice(0, 120)}`);
  }
  return image;
}

export class ScanFloorplanCard extends HTMLElement {
  private config?: CardConfig;
  private _hass?: Hass;
  private manifest?: Manifest;
  private view?: View;
  private renderer?: Renderer;
  private controls?: OrbitControls;
  private generation = 0;
  private frame = 0;
  private current = new Map<string, RGB>();
  private from = new Map<string, RGB>();
  private goal = new Map<string, RGB>();
  private fadeStart = 0;
  private buttons = new Map<string, HTMLButtonElement>();
  private stage: HTMLElement;
  private canvas!: HTMLCanvasElement;
  private message: HTMLElement;
  private viewBar: HTMLElement;
  private resize = new ResizeObserver(() => this.fit());

  constructor() {
    super();
    const root = this.attachShadow({ mode: "open" });
    root.innerHTML = `<style>${STYLE}</style><div class="card"><div class="stage"></div>
      <div class="views"></div><div class="message" role="status"></div></div>`;
    this.stage = root.querySelector(".stage")!;
    this.message = root.querySelector(".message")!;
    this.viewBar = root.querySelector(".views")!;
  }

  setConfig(config: CardConfig): void {
    if (!config?.package) throw new Error("Set 'package' to the folder holding manifest.json");
    this.config = config;
    if (this.isConnected) void this.load();
  }

  set hass(hass: Hass) {
    this._hass = hass;
    this.update();
  }

  getCardSize(): number {
    return 8;
  }

  connectedCallback(): void {
    this.resize.observe(this.stage);
    if (this.config) void this.load();
  }

  disconnectedCallback(): void {
    this.generation++;
    this.resize.disconnect();
    this.release();
  }

  get stats() {
    const gpu = this.renderer?.gpu;
    return gpu && { textureMB: gpu.textureBytes / 1e6, float: gpu.float, pixels: [this.canvas.width, this.canvas.height] };
  }

  /** Average time to draw one frame while the lights are changing, in ms. */
  measure(frames = 30): number {
    if (!this.renderer) return NaN;
    const { gpu } = this.renderer;
    let start = 0;
    for (let i = 0; i <= frames; i++) {
      // A tiny change, so that light is mixed afresh every time.
      const gains = new Map([...this.current].map(([id, c]) => [id, c.map((v) => v + i * 1e-3) as RGB]));
      this.renderer.draw({ gains, exposure: 1 });
      gpu.readPixel(0, 0);
      if (i === 0) start = performance.now();
    }
    const elapsed = performance.now() - start;
    this.draw();
    return elapsed / frames;
  }

  async showView(id: string): Promise<void> {
    const view = this.manifest?.views.find((v) => v.id === id);
    if (view) await this.loadView(view, ++this.generation);
  }

  private url(path: string): string {
    return `${this.config!.package.replace(/\/$/, "")}/${path}`;
  }

  /** Overridable, so that a page can supply files that aren't on a server. */
  protected async readManifest(): Promise<unknown> {
    const response = await fetch(this.url("manifest.json"));
    if (!response.ok) throw new Error(`Could not load the floor plan (${response.status})`);
    return response.json();
  }

  protected fileUrl(path: string): string {
    return this.url(path);
  }

  protected async readBytes(path: string): Promise<ArrayBuffer> {
    const response = await fetch(this.url(path));
    if (!response.ok) throw new Error(`Could not load ${path} (${response.status})`);
    return response.arrayBuffer();
  }

  private async load(): Promise<void> {
    const generation = ++this.generation;
    this.message.textContent = "Loading floor plan…";
    try {
      const manifest = checkManifest(await this.readManifest());
      if (generation !== this.generation) return;
      this.manifest = manifest;
      const view = manifest.views.find((v) => v.id === this.config!.view) ?? manifest.views[0];
      await this.loadView(view, generation);
    } catch (error) {
      if (generation === this.generation) this.fail(error);
    }
  }

  private async loadView(view: View, generation: number): Promise<void> {
    try {
      this.release();
      this.view = view;
      const ratio = view.type === "image" ? view.size[0] / view.size[1] : this.config!.aspect_ratio ?? 1.5;
      this.stage.style.aspectRatio = String(ratio);
      // A new canvas each time: a lost or released WebGL context can't be reused.
      this.canvas = document.createElement("canvas");
      this.canvas.setAttribute("role", "img");
      this.canvas.setAttribute("aria-label", `${this.manifest!.name}, ${view.name} view`);
      this.canvas.addEventListener("webglcontextlost", (e) => {
        e.preventDefault();
        // Browsers drop contexts under memory pressure, often while the tab is hidden.
        if (generation === this.generation) this.whenVisible(() => generation === this.generation && void this.showView(view.id));
      });
      this.stage.replaceChildren(this.canvas);
      const renderer = (this.renderer = view.type === "image" ? new ImageRenderer(this.canvas, view) : new OrbitRenderer(this.canvas, view));
      const current = () => generation === this.generation;
      const files: Files = {
        image: (name) => loadImage(this.fileUrl(view.path + name)),
        bytes: (name) => this.readBytes(view.path + name),
      };
      await renderer.load(files);
      const layers: [string, Layer][] = [["night", view.night], ["day", view.day], ...Object.entries(view.lights)];
      // One at a time: decoded images are large, and tablets run out of memory.
      for (const [id, layer] of layers) {
        if (!current()) return;
        const image = await files.image(layer.file);
        if (!current()) return;
        renderer.setLayer(id, image, layer);
      }
      if (renderer instanceof OrbitRenderer) {
        this.controls = new OrbitControls(this.canvas, renderer.pose, renderer.home, (pose) => {
          renderer.pose = pose;
          this.schedule();
        });
      }
      this.message.textContent = "";
      this.addButtons();
      this.current.clear();
      this.fit();
      this.update();
      this.dispatchEvent(new CustomEvent("floorplan-ready"));
    } catch (error) {
      if (generation === this.generation) this.fail(error);
    }
  }

  private whenVisible(action: () => void): void {
    if (!document.hidden) return void setTimeout(action, 200);
    const listener = () => {
      if (document.hidden) return;
      document.removeEventListener("visibilitychange", listener);
      action();
    };
    document.addEventListener("visibilitychange", listener);
  }

  private fail(error: unknown): void {
    // Releasing raises a "context lost" event, which must not start another attempt.
    this.generation++;
    this.release();
    this.stage.replaceChildren();
    this.stage.style.aspectRatio = "";
    this.message.textContent = error instanceof Error ? error.message : String(error);
  }

  private release(): void {
    cancelAnimationFrame(this.frame);
    this.frame = 0;
    this.renderer?.dispose();
    this.renderer = this.controls = undefined;
    this.buttons.clear();
  }

  private entityFor(lightId: string): string | undefined {
    return this.config?.entities?.[lightId] ?? this.manifest?.lights.find((l) => l.id === lightId)?.entityId;
  }

  private addButtons(): void {
    for (const id of Object.keys(this.view!.lights)) {
      const button = document.createElement("button");
      button.className = "light";
      button.setAttribute("aria-label", this.manifest!.lights.find((l) => l.id === id)?.name ?? id);
      this.handlePress(button, id);
      this.stage.append(button);
      this.buttons.set(id, button);
    }
    const bar: HTMLButtonElement[] = [];
    const add = (label: string, action: () => void, pressed?: boolean) => {
      const button = document.createElement("button");
      button.textContent = label;
      if (pressed !== undefined) button.setAttribute("aria-pressed", String(pressed));
      button.onclick = action;
      bar.push(button);
    };
    const { controls, renderer } = this;
    if (controls && renderer instanceof OrbitRenderer) {
      add("From above", () => controls.goTo(PLAN));
      add("Reset", () => controls.goTo(renderer.home));
    }
    const { views } = this.manifest!;
    if (views.length > 1) for (const v of views) add(v.name, () => void this.showView(v.id), v === this.view);
    this.viewBar.replaceChildren(...bar);
  }

  /** Tap toggles; hold opens Home Assistant's own dialog. */
  private handlePress(button: HTMLButtonElement, lightId: string): void {
    let timer = 0;
    let held = false;
    const cancel = () => clearTimeout(timer);
    const moreInfo = () => {
      held = true;
      const entityId = this.entityFor(lightId);
      if (entityId) this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId }, bubbles: true, composed: true }));
    };
    button.addEventListener("pointerdown", () => {
      held = false;
      cancel();
      timer = window.setTimeout(moreInfo, HOLD_MS);
    });
    for (const type of ["pointerup", "pointerleave", "pointercancel"]) button.addEventListener(type, cancel);
    button.addEventListener("contextmenu", (e) => e.preventDefault());
    button.addEventListener("click", () => {
      if (held) return void (held = false);
      const entity_id = this.entityFor(lightId);
      if (entity_id) this._hass?.callService("light", "toggle", { entity_id });
    });
  }

  private fit(): void {
    if (!this.view || !this.renderer) return;
    const ratio = Math.min(window.devicePixelRatio || 1, MAX_PIXEL_RATIO);
    // No point in drawing more pixels than were rendered.
    const most = this.view.type === "image" ? this.view.size[0] : MAX_WIDTH;
    const width = Math.min(most, Math.round(this.stage.clientWidth * ratio));
    if (!width) return;
    const height = Math.round((width * this.stage.clientHeight) / this.stage.clientWidth);
    if (this.canvas.width !== width || this.canvas.height !== height) {
      this.canvas.width = width;
      this.canvas.height = height;
      this.draw();
    }
  }

  private update(): void {
    if (!this.view || !this.renderer || !this._hass) return;
    const { states } = this._hass;
    const goal = new Map<string, RGB>();
    const day = daylight(states[this.config?.sun_entity ?? "sun.sun"]?.attributes.elevation);
    goal.set("night", [1 - day, 1 - day, 1 - day]);
    goal.set("day", [day, day, day]);
    for (const [id, button] of this.buttons) {
      const entity = states[this.entityFor(id) ?? ""];
      const color = lightColor(entity);
      goal.set(id, color);
      button.setAttribute("aria-pressed", String(entity?.state === "on"));
      button.classList.toggle("unavailable", !entity || entity.state === "unavailable");
      const peak = Math.max(...color, 1e-6);
      button.style.setProperty("--glow", `rgb(${color.map((c) => Math.round(255 * (c / peak) ** (1 / 2.2))).join(" ")})`);
    }
    // `hass` is set on every state change in the house, and few of them concern this card.
    const unchanged = goal.size === this.goal.size && [...goal].every(([k, v]) => this.goal.get(k)?.every((c, i) => c === v[i]));
    if (unchanged && this.current.size) return;
    this.goal = goal;
    if (!this.current.size) {
      this.current = new Map(goal);
      this.draw();
      return;
    }
    this.from = new Map(this.current);
    this.fadeStart = performance.now();
    this.schedule();
  }

  private schedule(): void {
    if (!this.frame) this.frame = requestAnimationFrame(this.step);
  }

  private step = (now: number): void => {
    const t = Math.min(1, Math.max(0, (now - this.fadeStart) / FADE_MS));
    const eased = t * (2 - t);
    for (const [id, goal] of this.goal) {
      const from = this.from.get(id) ?? [0, 0, 0];
      this.current.set(id, goal.map((g, i) => from[i] + (g - from[i]) * eased) as RGB);
    }
    this.frame = 0;
    this.controls?.tick(now);
    this.draw();
    const moving = this.renderer instanceof OrbitRenderer && this.renderer.moving;
    if (t < 1 || moving || this.controls?.turning) this.schedule();
  };

  private draw(): void {
    // Like an eye or camera: open up at night, close down by day.
    const day = this.current.get("day")?.[0] ?? 0;
    if (!this.renderer || !this.current.size) return;
    this.renderer.draw({ gains: this.current, exposure: 1 - 0.45 * day });
    for (const [id, button] of this.buttons) {
      const [x, y] = this.renderer.locate(id);
      button.style.left = `${x * 100}%`;
      button.style.top = `${y * 100}%`;
      button.hidden = x < 0 || x > 1 || y < 0 || y > 1;
    }
  }
}
