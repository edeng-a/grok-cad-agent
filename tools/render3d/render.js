#!/usr/bin/env node
// tools/render3d/render.js — product stills and turntable videos of the parts, rendered by
// three.js (viewer.html) in headless Chromium through the preinstalled Playwright.
//
//   python tools/export_mesh.py --all media/build          # meshes + manifest.json
//   node tools/render3d/render.js --meshes media/build --out docs/media/parts
//   node tools/render3d/render.js ... --only flange --no-video
//
// Writes <key>.png (1600 x 1200, supersampled) and <key>.mp4 (1280 x 720, 30 fps, one turn).
// Needs: `npm install` in tools/render3d (three.js), ffmpeg on PATH for the videos.
"use strict";
const { chromium } = require("playwright");
const http = require("http");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { execFileSync } = require("child_process");

const args = process.argv.slice(2);
const opt = (name, dflt) => {
  const i = args.indexOf(`--${name}`);
  return i >= 0 ? args[i + 1] : dflt;
};
const flag = (name) => args.includes(`--${name}`);
const MESHES = path.resolve(opt("meshes", "media/build"));
const OUT = path.resolve(opt("out", "docs/media/parts"));
const ONLY = opt("only", null);
const FRAMES = parseInt(opt("frames", "150"), 10);

const MIME = { ".html": "text/html", ".js": "text/javascript", ".json": "application/json" };

function serve() {
  const root = __dirname;
  const server = http.createServer((req, res) => {
    const url = decodeURIComponent(req.url.split("?")[0]);
    const file = url.startsWith("/m/")
      ? path.join(MESHES, path.basename(url))
      : path.join(root, path.normalize(url).replace(/^(\.\.[/\\])+/, ""));
    fs.readFile(file, (err, body) => {
      if (err) { res.writeHead(404); res.end(); return; }
      res.writeHead(200, { "content-type": MIME[path.extname(file)] || "application/octet-stream" });
      res.end(body);
    });
  });
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () => resolve(server)));
}

async function open(browser, port, part, w, h, pr) {
  const page = await browser.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: 1 });
  const p = new URLSearchParams({ model: `/m/${part.key}.json`, finish: part.finish,
                                  az: part.az, el: part.el, flip: part.flip, w, h, pr });
  page.on("pageerror", (e) => console.error(`  page error (${part.key}): ${e.message}`));
  await page.goto(`http://127.0.0.1:${port}/viewer.html?${p}`);
  await page.waitForFunction(() => window.ready === true, null, { timeout: 120000 });
  return page;
}

(async () => {
  const manifest = JSON.parse(fs.readFileSync(path.join(MESHES, "manifest.json"), "utf8"))
    .filter((p) => !ONLY || p.key.includes(ONLY));
  fs.mkdirSync(OUT, { recursive: true });
  const server = await serve();
  const port = server.address().port;
  const browser = await chromium.launch({ args: ["--use-angle=swiftshader",
                                                 "--enable-unsafe-swiftshader"] });
  for (const part of manifest) {
    const t0 = Date.now();
    if (!flag("no-still")) {
      const page = await open(browser, port, part, 1600, 1200, 2);
      await page.screenshot({ path: path.join(OUT, `${part.key}.png`) });
      await page.close();
    }
    if (!flag("no-video")) {
      const page = await open(browser, port, part, 1280, 720, 1.5);
      await page.evaluate(() => window.api.frame(0.8, [0, 30, 60, 90, 120, 150, 180, 210,
                                                       240, 270, 300, 330]));
      const tmp = fs.mkdtempSync(path.join(os.tmpdir(), `tt-${part.key}-`));
      for (let i = 0; i < FRAMES; i++) {
        await page.evaluate((a) => window.api.setSpin(a), (360 * i) / FRAMES);
        await page.screenshot({ path: path.join(tmp, `${String(i).padStart(4, "0")}.png`) });
      }
      await page.close();
      execFileSync("ffmpeg", ["-y", "-loglevel", "error", "-framerate", "30",
                              "-i", path.join(tmp, "%04d.png"), "-c:v", "libx264",
                              "-preset", "slow", "-crf", "23", "-pix_fmt", "yuv420p",
                              "-movflags", "+faststart", path.join(OUT, `${part.key}.mp4`)]);
      fs.rmSync(tmp, { recursive: true, force: true });
    }
    console.log(`${part.key.padEnd(14)} ${((Date.now() - t0) / 1000).toFixed(1)} s`);
  }
  await browser.close();
  server.close();
})().catch((e) => { console.error(e); process.exit(1); });
