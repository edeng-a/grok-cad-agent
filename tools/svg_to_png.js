#!/usr/bin/env node
// tools/svg_to_png.js — render an SVG drawing to PNG with headless Chromium (Playwright).
//
//   node tools/svg_to_png.js in.svg out.png [widthPx]
//
// widthPx defaults to 2480 (A3 landscape at ~150 dpi). The height follows the SVG viewBox
// aspect ratio. The page background is white. Uses the preinstalled Playwright package; no
// browser download is attempted.
'use strict';

const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright');

function usage() {
  console.error('usage: node tools/svg_to_png.js in.svg out.png [widthPx]');
  process.exit(2);
}

function aspect(svg) {
  const vb = svg.match(/viewBox\s*=\s*["']([^"']+)["']/);
  if (vb) {
    const p = vb[1].trim().split(/[\s,]+/).map(Number);
    if (p.length === 4 && p[2] > 0 && p[3] > 0) return p[3] / p[2];
  }
  const w = svg.match(/<svg[^>]*\swidth\s*=\s*["']([\d.]+)/);
  const h = svg.match(/<svg[^>]*\sheight\s*=\s*["']([\d.]+)/);
  if (w && h && Number(w[1]) > 0) return Number(h[1]) / Number(w[1]);
  return 297 / 420;
}

async function main() {
  const [inp, out, widthArg] = process.argv.slice(2);
  if (!inp || !out) usage();
  const width = widthArg ? parseInt(widthArg, 10) : 2480;
  if (!Number.isFinite(width) || width < 16 || width > 20000) {
    console.error(`bad width: ${widthArg}`);
    process.exit(2);
  }
  let svg = fs.readFileSync(inp, 'utf8');
  const height = Math.round(width * aspect(svg));
  svg = svg.replace(/^﻿?\s*<\?xml[^>]*\?>/, '');   // inline SVG must not carry an XML prolog

  const html = '<!doctype html><html><head><meta charset="utf-8"><style>' +
    'html,body{margin:0;padding:0;background:#fff;overflow:hidden}' +
    `svg{display:block;width:${width}px;height:${height}px}` +
    '</style></head><body>' + svg + '</body></html>';

  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({ viewport: { width, height }, deviceScaleFactor: 1 });
    await page.setContent(html, { waitUntil: 'load' });
    await page.evaluate(() => document.fonts.ready);
    fs.mkdirSync(path.dirname(path.resolve(out)), { recursive: true });
    await page.screenshot({ path: out, clip: { x: 0, y: 0, width, height }, omitBackground: false });
  } finally {
    await browser.close();
  }
}

main().catch((err) => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
