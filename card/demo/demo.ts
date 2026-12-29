/** Stands in for Home Assistant: keeps light states and passes them to the card. */
import type { Hass, ScanFloorplanCard } from "../src/card.ts";
import type { EntityState } from "../src/color.ts";

const LIGHTS = [
  ["living_ceiling", "Living room ceiling"],
  ["floor_lamp", "Floor lamp"],
  ["tv_strip", "TV backlight"],
  ["dining_pendant", "Dining pendant"],
  ["counter_strip", "Counter strip"],
] as const;
type Id = (typeof LIGHTS)[number][0];
type Color = { name: string; css: string; attributes: Record<string, unknown> };

const white = (name: string, css: string, kelvin: number): Color => ({ name, css, attributes: { color_mode: "color_temp", color_temp_kelvin: kelvin } });
const hue = (name: string, rgb: number[]): Color => ({ name, css: `rgb(${rgb})`, attributes: { color_mode: "rgb", rgb_color: rgb } });
const COLORS: Color[] = [
  white("Warm white", "#ffc98a", 2700),
  white("Cool white", "#dfeaff", 6000),
  hue("Red", [255, 60, 40]),
  hue("Green", [60, 230, 110]),
  hue("Blue", [50, 90, 255]),
  hue("Purple", [190, 60, 255]),
];

interface LightState { on: boolean; brightness: number; color: number }
const off = (): LightState => ({ on: false, brightness: 255, color: 0 });
const on = (percent: number, color = 0): LightState => ({ on: true, brightness: Math.round(percent * 2.55), color });
const SCENES: Record<string, Partial<Record<Id, LightState>>> = {
  Evening: { floor_lamp: on(80), tv_strip: on(70, 4), dining_pendant: on(55), counter_strip: on(45) },
  Everything: Object.fromEntries(LIGHTS.map(([id]) => [id, on(100)])),
  Film: { tv_strip: on(100, 5), floor_lamp: on(12) },
  Dinner: { dining_pendant: on(90), counter_strip: on(25), floor_lamp: on(35) },
  "All off": {},
};

const card = document.querySelector("scan-floorplan-card") as ScanFloorplanCard;
const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const lights = Object.fromEntries(LIGHTS.map(([id]) => [id, off()])) as Record<Id, LightState>;
let elevation = -10;

const hass = (): Hass => {
  const states: Record<string, EntityState> = { "sun.sun": { state: elevation > 0 ? "above_horizon" : "below_horizon", attributes: { elevation } } };
  for (const [id] of LIGHTS) {
    const l = lights[id];
    states[`light.${id}`] = { state: l.on ? "on" : "off", attributes: l.on ? { brightness: l.brightness, ...COLORS[l.color].attributes } : {} };
  }
  return {
    states,
    callService: (_domain, _service, data) => {
      const id = String(data.entity_id).replace("light.", "") as Id;
      lights[id].on = !lights[id].on;
      render();
    },
  };
};

function render(): void {
  card.hass = hass();
  for (const [id] of LIGHTS) {
    const l = lights[id];
    $<HTMLInputElement>(`${id}-on`).checked = l.on;
    $<HTMLInputElement>(`${id}-level`).value = String(Math.round(l.brightness / 2.55));
    document.querySelectorAll(`#${id}-colors button`).forEach((b, i) => b.setAttribute("aria-pressed", String(i === l.color)));
  }
  const names: [number, string][] = [[-6, "night"], [0, "twilight"], [8, "low sun"], [99, "day"]];
  $("sun-label").textContent = `Time of day: ${names.find(([limit]) => elevation <= limit)![1]}`;
}

$("lights").innerHTML = LIGHTS.map(([id, name]) => `<div class="light">
  <label class="name"><input type="checkbox" id="${id}-on">${name}</label>
  <input type="range" id="${id}-level" min="1" max="100" aria-label="${name} brightness">
  <div class="colors" id="${id}-colors">${COLORS.map((c) => `<button type="button" aria-label="${name}: ${c.name}" title="${c.name}" style="--c:${c.css}"><span></span></button>`).join("")}</div>
</div>`).join("");

for (const [id] of LIGHTS) {
  $(`${id}-on`).addEventListener("change", (e) => { lights[id].on = (e.target as HTMLInputElement).checked; render(); });
  $(`${id}-level`).addEventListener("input", (e) => {
    Object.assign(lights[id], { on: true, brightness: Math.round(Number((e.target as HTMLInputElement).value) * 2.55) });
    render();
  });
  document.querySelectorAll(`#${id}-colors button`).forEach((b, color) => b.addEventListener("click", () => { Object.assign(lights[id], { on: true, color }); render(); }));
}

for (const [name, scene] of Object.entries(SCENES)) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = name;
  button.onclick = () => {
    for (const [id] of LIGHTS) lights[id] = { ...(scene[id] ?? { ...lights[id], on: false }) };
    render();
  };
  $("scenes").append(button);
}
$("sun").addEventListener("input", (e) => { elevation = Number((e.target as HTMLInputElement).value); render(); });

/** Copies the light layers until there are 30, to see how a full-size home would run. */
async function addExtraLights(): Promise<void> {
  const { renderer, view, current } = card as any;
  const real = Object.entries<any>(view.lights);
  for (let i = real.length; i < 30; i++) {
    const [id, layer] = real[i % real.length];
    const image = new Image();
    image.src = `home/${view.path}${layer.file}`;
    await image.decode();
    renderer.setLayer(`extra-${i}`, image, { ...layer, scale: layer.scale * 0.001 });
    current.set(`extra-${i}`, [1, 1, 1]);
    if (!current.get(id)) current.set(id, [0, 0, 0]);
  }
}

$("check").addEventListener("click", async () => {
  const button = $<HTMLButtonElement>("check");
  const result = $("result");
  button.disabled = true;
  try {
    const report = (count: number) => {
      const ms = card.measure();
      const s = card.stats!;
      return `${count} lights: ${ms.toFixed(1)} ms per frame, ${Math.round(s.textureMB)} MB of graphics memory`;
    };
    result.textContent = "Measuring…";
    await new Promise((r) => setTimeout(r, 50));
    const first = report(LIGHTS.length);
    const { pixels, float } = card.stats!;
    await addExtraLights();
    result.textContent = `${first}\n${report(30)}\nDrawing ${pixels[0]} × ${pixels[1]}, ${float ? "full" : "reduced"} colour precision.\nUnder 16 ms is perfectly smooth; under 33 ms is fine.`;
  } catch (error) {
    result.textContent = `The check failed: ${error instanceof Error ? error.message : error}`;
  }
  await card.showView((card as any).view.id);
  button.disabled = false;
});

Object.assign(lights, SCENES.Evening);
lights.living_ceiling = off();
card.setConfig({ package: "home" });
render();
