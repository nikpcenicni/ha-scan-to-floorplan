import assert from "node:assert/strict";
import { test } from "node:test";
import { build } from "esbuild";

const load = async (path) => {
  const { outputFiles } = await build({ entryPoints: [new URL(path, import.meta.url).pathname], bundle: true, format: "esm", write: false });
  return import(`data:text/javascript;base64,${Buffer.from(outputFiles[0].text).toString("base64")}`);
};
const { lightColor, daylight } = await load("../src/color.ts");
const { Camera, hiddenWalls } = await load("../src/camera.ts");
const on = (attributes = {}) => ({ state: "on", attributes });
const near = (a, b, tolerance = 1e-6) => assert.ok(Math.abs(a - b) <= tolerance, `${a} is not close to ${b}`);

test("lights that are off, missing or unavailable give no light", () => {
  for (const entity of [undefined, { state: "off", attributes: {} }, { state: "unavailable", attributes: {} }]) {
    assert.deepEqual(lightColor(entity), [0, 0, 0]);
  }
});

test("a light without brightness is at full", () => {
  assert.deepEqual(lightColor(on()), lightColor(on({ brightness: 255 })));
});

test("dimming changes brightness and not hue", () => {
  const full = lightColor(on({ color_mode: "rgb", rgb_color: [255, 60, 40], brightness: 255 }));
  const dim = lightColor(on({ color_mode: "rgb", rgb_color: [255, 60, 40], brightness: 100 }));
  assert.ok(dim[0] < full[0]);
  near(dim[1] / dim[0], full[1] / full[0]);
});

test("colour temperature wins over the rgb_color Home Assistant also reports", () => {
  const entity = { color_mode: "color_temp", color_temp_kelvin: 2700, rgb_color: [0, 0, 255] };
  const [r, , b] = lightColor(on(entity));
  assert.ok(r > b);
  const [r2, , b2] = lightColor(on({ ...entity, color_temp_kelvin: 6500 }));
  assert.ok(b2 / r2 > b / r);
});

test("black gives no light rather than NaN", () => {
  assert.deepEqual(lightColor(on({ color_mode: "rgb", rgb_color: [0, 0, 0] })), [0, 0, 0]);
});

test("daylight runs from night to day", () => {
  assert.equal(daylight(undefined), 0);
  assert.equal(daylight(-20), 0);
  assert.equal(daylight(40), 1);
  assert.ok(daylight(3) > 0 && daylight(3) < 1);
});

test("the camera frames the home from every angle", () => {
  const lo = [0, 0, 0];
  const hi = [9, 2.5, 4];
  const camera = new Camera([lo, hi]);
  for (let azimuth = 0; azimuth < 360; azimuth += 15) {
    for (const elevation of [18, 45, 70, 90]) {
      for (const aspect of [0.7, 1.5, 2.2]) {
        camera.aim({ azimuth, elevation, zoom: 1 }, aspect);
        // The floor must always fit; the tops of hidden walls need not.
        for (const x of [lo[0], hi[0]]) for (const z of [lo[2], hi[2]]) {
          for (const v of camera.project([x, 0, z])) assert.ok(v > 0 && v < 1, `${azimuth}/${elevation}/${aspect}: ${v}`);
        }
      }
    }
  }
});

test("looking straight down keeps north at the top", () => {
  const camera = new Camera([[0, 0, 0], [4, 2, 4]]);
  camera.aim({ azimuth: 0, elevation: 90, zoom: 1 }, 1);
  assert.ok(camera.project([2, 0, 0])[1] < camera.project([2, 0, 4])[1]);
  assert.ok(camera.project([0, 0, 2])[0] < camera.project([4, 0, 2])[0]);
});

test("walls hide only when a room is behind them", () => {
  const walls = [
    { id: "north", normal: [0, 1], rooms: [true, false] },
    { id: "south", normal: [0, 1], rooms: [false, true] },
    { id: "inner", normal: [0, 1], rooms: [true, true] },
  ];
  const hidden = (azimuth, elevation = 40) => [...hiddenWalls(walls, { azimuth, elevation, zoom: 1 })];
  assert.deepEqual(hidden(0), ["south", "inner"]);
  assert.deepEqual(hidden(180), ["north", "inner"]);
  assert.deepEqual(hidden(0, 90), ["north", "south", "inner"]);
});
