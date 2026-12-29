/** Drives the built demo in Chromium. Needs Playwright, which is not a dependency of the card. */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import { after, before, beforeEach, test } from "node:test";

const { chromium } = createRequire(import.meta.url)("playwright");
const PORT = 8123 + Math.floor(Math.random() * 1000);
const url = `http://localhost:${PORT}/`;
let server, browser, page;
const errors = [];

const ready = () => page.waitForFunction(() => {
  const card = document.querySelector("scan-floorplan-card");
  return card.stats && card.shadowRoot.querySelectorAll(".light").length === 5;
}, null, { timeout: 20000 });
const run = (body) => page.evaluate(`(() => { const card = document.querySelector("scan-floorplan-card"); ${body} })()`);
const light = (name) => page.locator("scan-floorplan-card").getByRole("button", { name, exact: true });

before(async () => {
  server = spawn("node", [new URL("../scripts/serve.mjs", import.meta.url).pathname], { env: { ...process.env, PORT } });
  await new Promise((resolve) => server.stdout.once("data", resolve));
  browser = await chromium.launch({ args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });
  page = await browser.newPage({ viewport: { width: 700, height: 900 }, reducedMotion: "reduce", hasTouch: false });
  page.on("pageerror", (e) => errors.push(e.message));
});
after(async () => {
  await browser?.close();
  server?.kill();
});
beforeEach(async () => {
  errors.length = 0;
  await page.goto(url);
  await ready();
});

test("tapping a light switches it", async () => {
  const lamp = light("Floor lamp");
  assert.equal(await lamp.getAttribute("aria-pressed"), "true");
  await lamp.click();
  assert.equal(await lamp.getAttribute("aria-pressed"), "false");
  assert.equal(await page.locator("#floor_lamp-on").isChecked(), false);
  assert.deepEqual(errors, []);
});

test("holding opens the entity's dialog and does not switch it", async () => {
  await run(`window.asked = []; document.addEventListener("hass-more-info", (e) => asked.push(e.detail.entityId))`);
  await light("Floor lamp").click({ delay: 700 });
  assert.deepEqual(await page.evaluate("asked"), ["light.floor_lamp"]);
  assert.equal(await light("Floor lamp").getAttribute("aria-pressed"), "true");
});

test("dragging turns the 3D view, and light buttons follow", async () => {
  const pose = () => run("return card.renderer.pose.azimuth");
  const left = () => light("TV backlight").evaluate((b) => b.style.left);
  const [before, at] = [await pose(), await left()];
  const box = await page.locator("scan-floorplan-card canvas").boundingBox();
  await page.mouse.move(box.x + 60, box.y + box.height - 30);
  await page.mouse.down();
  await page.mouse.move(box.x + 260, box.y + box.height - 30, { steps: 4 });
  await page.mouse.up();
  await page.waitForTimeout(300);
  assert.notEqual(await pose(), before);
  assert.notEqual(await left(), at);
});

test("'From above' looks straight down", async () => {
  await page.getByRole("button", { name: "From above" }).click();
  await page.waitForFunction(() => document.querySelector("scan-floorplan-card").renderer.pose.elevation === 90);
});

test("light adds up: two lamps together equal the sum of each alone", async () => {
  // Compared before tone mapping, by reading the mixed light itself.
  const sums = await run(`
    const { mixer, gpu, lightSize: n } = card.renderer, { gl } = gpu;
    const mix = (...ids) => {
      const { texture } = mixer.mix(new Map(ids.map((id) => [id, [0.5, 0.5, 0.5]])), n, n);
      const f = gl.createFramebuffer(); gl.bindFramebuffer(gl.FRAMEBUFFER, f);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
      const out = new Float32Array(n * n * 4); gl.readPixels(0, 0, n, n, gl.RGBA, gl.FLOAT, out);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null); return out;
    };
    const a = mix("floor_lamp"), b = mix("dining_pendant"), both = mix("floor_lamp", "dining_pendant");
    let worst = 0, total = 0;
    for (let i = 0; i < both.length; i += 4) { worst = Math.max(worst, Math.abs(both[i] - a[i] - b[i])); total += both[i]; }
    return { worst, total };`);
  assert.ok(sums.total > 100, "the layers are empty");
  assert.ok(sums.worst < 0.005, `differs by ${sums.worst}`);
});

test("the fixed image view loads and switches back", async () => {
  await page.getByRole("button", { name: "Image", exact: true }).click();
  await page.waitForFunction(() => document.querySelector("scan-floorplan-card").view.type === "image");
  await ready();
  assert.equal(await page.getByRole("button", { name: "From above" }).count(), 0);
  await page.getByRole("button", { name: "3D", exact: true }).click();
  await page.waitForFunction(() => document.querySelector("scan-floorplan-card").view.type === "orbit");
  await ready();
  assert.deepEqual(errors, []);
});

test("recovers when the browser drops the graphics context", async () => {
  await run(`window.old = card.renderer; old.gpu.gl.getExtension("WEBGL_lose_context").loseContext()`);
  await page.waitForFunction(() => {
    const card = document.querySelector("scan-floorplan-card");
    return card.renderer && card.renderer !== window.old && card.shadowRoot.querySelectorAll(".light").length === 5;
  }, null, { timeout: 15000 });
});

test("can be taken off the page and put back", async () => {
  await run(`const parent = card.parentElement, next = card.nextSibling; card.remove(); parent.insertBefore(card, next)`);
  await page.waitForTimeout(200);
  await ready();
  assert.deepEqual(errors, []);
});

test("says what is wrong when the package is missing", async () => {
  await run(`card.setConfig({ package: "nowhere" })`);
  await page.getByText("Could not load the floor plan (404)").waitFor();
  await page.waitForTimeout(600);
  assert.equal(await run(`return card.shadowRoot.querySelector(".message").textContent`), "Could not load the floor plan (404)");
});

test("the tablet check reports both measurements", async () => {
  await page.getByRole("button", { name: "Run check" }).click();
  await page.getByText(/30 lights: [\d.]+ ms per frame/).waitFor({ timeout: 45000 });
  await ready();
});
