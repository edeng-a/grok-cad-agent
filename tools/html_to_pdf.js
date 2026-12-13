#!/usr/bin/env node
// tools/html_to_pdf.js — print an HTML file to PDF with headless Chromium (preinstalled
// Playwright). The page sets its own size with @page (A4 portrait or landscape).
//
//   node tools/html_to_pdf.js docs/catalog.html docs/catalog.pdf
//   node tools/html_to_pdf.js docs/catalog.html --png-pages out/dir   # one PNG per page (QA)
"use strict";
const { chromium } = require("playwright");
const path = require("path");
const fs = require("fs");

(async () => {
  const [src, dst] = process.argv.slice(2);
  const pngDir = process.argv.includes("--png-pages")
    ? process.argv[process.argv.indexOf("--png-pages") + 1] : null;
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1240, height: 1754 } });
  await page.goto("file://" + path.resolve(src), { waitUntil: "networkidle" });
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(300);
  // .page boxes clip their content (overflow: hidden): report any page whose content runs over
  const over = await page.evaluate(() => [...document.querySelectorAll(".page")].map((el, i) => {
    const bottom = el.getBoundingClientRect().bottom;
    const pad = parseFloat(getComputedStyle(el).paddingBottom);
    let worst = 0, who = "";
    el.querySelectorAll("*").forEach((c) => {
      if (c.closest(".run-foot, .foot, .bare, svg") || getComputedStyle(c).position === "absolute") return;
      const d = c.getBoundingClientRect().bottom - (bottom - pad);
      if (d > worst) {
        worst = d;
        who = `${c.tagName.toLowerCase()}.${c.className} "${(c.textContent || "").trim().slice(0, 40)}"`;
      }
    });
    return [i + 1, Math.round(worst), who];
  }).filter(([, px]) => px > 1));
  for (const [n, px, who] of over) console.warn(`page ${n}: ${px}px into the bottom margin: ${who}`);
  if (pngDir) {
    fs.mkdirSync(pngDir, { recursive: true });
    await page.emulateMedia({ media: "print" });
    const pages = await page.locator(".page").all();
    for (let i = 0; i < pages.length; i++) {
      await pages[i].screenshot({ path: path.join(pngDir, `page-${String(i + 1).padStart(2, "0")}.png`) });
    }
    console.log(`wrote ${pages.length} page images to ${pngDir}`);
  } else {
    await page.pdf({ path: dst, preferCSSPageSize: true, printBackground: true });
    console.log("wrote", dst);
  }
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
