import { build } from "esbuild";
import { cp, mkdir } from "node:fs/promises";

const root = new URL("..", import.meta.url).pathname;
await mkdir(`${root}dist`, { recursive: true });
await build({
  absWorkingDir: root,
  entryPoints: { "scan-floorplan-card": "src/index.ts", demo: "demo/demo.ts" },
  outdir: "dist",
  bundle: true,
  format: "iife",
  // Older wall tablets: Android WebView 80 and iPadOS 15 (the first with WebGL 2).
  target: ["chrome80", "safari15"],
});
await cp(`${root}demo/index.html`, `${root}dist/index.html`);
await cp(`${root}demo/home`, `${root}dist/home`, { recursive: true });
