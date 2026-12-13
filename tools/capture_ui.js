#!/usr/bin/env node
// tools/capture_ui.js — screenshots and a screen recording of the Streamlit app, driven by the
// preinstalled Playwright. Start the app first:
//
//   streamlit run app.py --server.port 8501 --client.toolbarMode minimal &
//   node tools/capture_ui.js --url http://localhost:8501 --out docs/media/ui
//   node tools/capture_ui.js ... --live "a 40 x 30 x 6 plate, R4 corners"   # needs a server key
//
// Demo mode (default) replays examples/l_bracket.py through the real CadQuery runner; nothing
// is sent to a model. --live switches demo mode off and runs the typed prompt on the provider
// the sidebar starts with (Claude when ANTHROPIC_API_KEY or an `ant auth login` profile exists).
"use strict";
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");
const { execFileSync } = require("child_process");

const args = process.argv.slice(2);
const opt = (name, dflt) => {
  const i = args.indexOf(`--${name}`);
  return i >= 0 ? args[i + 1] : dflt;
};
const URL = opt("url", "http://localhost:8501");
const OUT = path.resolve(opt("out", "docs/media/ui"));
const LIVE = opt("live", null);
const PREFIX = LIVE ? "live" : "demo";
const VIEW = { width: 1440, height: 900 };

async function settle(page, ms = 600) {
  await page.waitForLoadState("networkidle").catch(() => {});
  await page.waitForTimeout(ms);
}

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const videoDir = fs.mkdtempSync(path.join(OUT, ".video-"));
  const browser = await chromium.launch();
  const context = await browser.newContext({
    viewport: VIEW, deviceScaleFactor: 2,
    recordVideo: { dir: videoDir, size: VIEW },
  });
  const page = await context.newPage();
  const shot = async (name, locator) => {
    const file = path.join(OUT, `${PREFIX}-${name}.png`);
    await (locator || page).screenshot({ path: file });
    console.log("wrote", path.relative(process.cwd(), file));
  };

  await page.goto(URL);
  await page.getByText("Describe the part, or snap your sketch").waitFor({ timeout: 60000 });
  await settle(page, 1200);
  await shot("01-start");

  if (LIVE) {
    await page.getByText("Demo mode (no API key)").click();
    await settle(page);
    await shot("02-provider", page.locator('[data-testid="stSidebar"]'));
    await page.getByLabel("Part description").fill(LIVE);
    await page.getByRole("button", { name: "Generate part" }).click();
  } else {
    await page.getByRole("button", { name: /L-bracket/ }).click();
  }

  // wait for the build: the status label turns into "Built in …"
  await page.getByText(/Built in [0-9.]+s/).waitFor({ timeout: LIVE ? 900000 : 120000 });
  await page.locator('[data-testid="stPlotlyChart"]').first().waitFor();
  await settle(page, 2500);
  // bring the result (metrics, 3D view, geometry check) to the top of the scrolling main area
  const top = async (locator) => locator.first().evaluate((el) => el.scrollIntoView({ block: "start" }));
  await top(page.getByText("Attempts", { exact: true }));
  await page.mouse.move(VIEW.width - 20, 20);
  await settle(page, 800);
  await shot("03-result");

  // turn the 3D view a little, the way a reviewer would
  const chart = page.locator('[data-testid="stPlotlyChart"]').first();
  const box = await chart.boundingBox();
  if (box) {
    const cx = box.x + box.width / 2, cy = box.y + box.height / 2;
    await page.mouse.move(cx, cy);
    await page.mouse.down();
    for (let i = 1; i <= 30; i++) {
      await page.mouse.move(cx + i * 6, cy + i * 1.2);
      await page.waitForTimeout(30);
    }
    await page.mouse.up();
    await page.waitForTimeout(800);
    await shot("04-viewer", chart);
  }

  // the run log and the timeline
  for (const label of [/Self-correction timeline/, /Run log/]) {
    const expander = page.getByText(label).first();
    if (await expander.count()) {
      await expander.click();
      await page.waitForTimeout(500);
    }
  }
  await top(page.getByText(/Self-correction timeline/));
  await settle(page, 1200);
  await shot("05-log");

  if (!LIVE) {  // the Claude / Grok settings, with no key in the field
    await page.mouse.wheel(0, -3000);
    await page.getByText("Demo mode (no API key)").click();
    await settle(page, 1200);
    await shot("02-provider", page.locator('[data-testid="stSidebar"]'));
  }

  await context.close();  // finishes the video file
  await browser.close();
  const webm = fs.readdirSync(videoDir).find((f) => f.endsWith(".webm"));
  if (webm) {
    const mp4 = path.join(OUT, `${PREFIX}-walkthrough.mp4`);
    execFileSync("ffmpeg", ["-y", "-loglevel", "error", "-i", path.join(videoDir, webm),
                            "-c:v", "libx264", "-preset", "slow", "-crf", "26",
                            "-pix_fmt", "yuv420p", "-movflags", "+faststart", mp4]);
    console.log("wrote", path.relative(process.cwd(), mp4));
  }
  fs.rmSync(videoDir, { recursive: true, force: true });
})().catch((e) => { console.error(e); process.exit(1); });
