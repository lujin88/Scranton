#!/usr/bin/env node
// post-render: one LinkedIn / X post video from a script, in about a minute, no designer in the loop.
//
// Lu, 12-15: "Grok 出文案很快 … 图片格式也已经定了嘛，我不理解为什么每次都那么慢" and she wants to
// post a series, about three a week. Writing is fast; what was slow was a picture team re-deciding the
// look on every post. Here the look is fixed (template.html) and a post is only words and which
// drawing of which character to show.
//
//   node render.mjs <script.txt | post.json> [--cast dir] [--out dir] [--fps 30]
//
// Script format (Grok writes this under the post text):
//   SERIES: Pick 3 #1
//   HANDLE: lujin.me
//   CAST: designer = Designer agent, reviewer = Reviewer agent
//   designer[happy]: Done! Looks great.
//   reviewer[typing]: Contrast fails. Error state missing.
//
// Cast folder: <cast>/<id>/avatar.png and one picture per pose (<pose>.png), or a few frames of it
// (<pose>-1.png, <pose>-2.png …) that play as a loop. A pose that isn't there
// falls back to neutral.png, then to the first picture of that character, and the run says so.
// Out: post.mp4 (1080×1350, H.264, 30 fps, no sound), cover.png, sheet.png (one frame per scene,
// for the "看这几张" card to Lu). Needs `playwright` (found like page-walk.mjs) and ffmpeg.
import { createRequire } from 'node:module';
import { execSync, spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const here = path.dirname(new URL(import.meta.url).pathname);
const args = process.argv.slice(2);
const opt = (n, d) => { const i = args.indexOf('--' + n); return i >= 0 && args[i + 1] ? args[i + 1] : d; };
const input = args.find((a, i) => !a.startsWith('--') && !(i > 0 && args[i - 1].startsWith('--')));
if (!input) { console.error('usage: node render.mjs <script.txt | post.json> [--cast dir] [--out dir] [--fps 30]'); process.exit(2); }
const castDir = path.resolve(opt('cast', path.join(path.dirname(path.resolve(input)), 'cast')));
const outDir = path.resolve(opt('out', path.join(path.dirname(path.resolve(input)), 'out')));
const fps = Number(opt('fps', 30));
fs.mkdirSync(outDir, { recursive: true });

function parseScript(text) {
  const post = { series: '', handle: '', cast: {}, scenes: [], end: null };
  for (const raw of String(text).split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    let m;
    if ((m = line.match(/^SERIES\s*[:：]\s*(.+)$/i))) post.series = m[1].trim();
    else if ((m = line.match(/^HANDLE\s*[:：]\s*(.+)$/i))) post.handle = m[1].trim();
    else if ((m = line.match(/^CAST\s*[:：]\s*(.+)$/i))) {
      for (const part of m[1].split(/[,，]/)) { const [id, ...name] = part.split('='); if (id && name.length) post.cast[id.trim()] = name.join('=').trim(); }
    } else if ((m = line.match(/^END(?:\s+([\w-]+)(?:\[([\w-]+)\])?)?\s*[:：]\s*(.+)$/i))) post.end = { title: m[3].trim(), points: [], who: m[1] || '', pose: m[2] || '' };
    else if ((m = line.match(/^[-•·]\s*(.+)$/)) && post.end) post.end.points.push(m[1].trim());
    else if ((m = line.match(/^([\w-]+)\s*(?:\[([\w-]+)\])?\s*[:：]\s*(.+)$/))) post.scenes.push({ who: m[1], pose: m[2] || 'neutral', text: m[3].trim() });
  }
  return post;
}

function loadPlaywright() {
  const places = [process.env.DS_CHECK_MODULES, process.cwd(), here, path.join(os.homedir(), '.scranton/node-tools/playwright-1.64.1'),
    path.join(os.homedir(), 'LuJin-Portfolio')].filter(Boolean);
  try { places.push(execSync('npm root -g', { stdio: ['ignore', 'pipe', 'ignore'] }).toString().trim() + '/..'); } catch (_) { /* no npm */ }
  for (const dir of places) for (const name of ['playwright', '@playwright/test', 'playwright-core']) {
    try { return createRequire(path.join(dir, 'x.js'))(name); } catch (_) { /* next */ }
  }
  console.error('post-render needs the playwright package. Set DS_CHECK_MODULES=/path/to/a/project/that/has/it.');
  process.exit(2);
}

const dataUrl = (p) => `data:image/${path.extname(p).slice(1).replace('jpg', 'jpeg')};base64,${fs.readFileSync(p).toString('base64')}`;
function pick(who, pose, warn) {
  const dir = path.join(castDir, who);
  if (!fs.existsSync(dir)) throw new Error(`no cast folder for "${who}" (${dir})`);
  const files = fs.readdirSync(dir).filter((f) => /\.(png|jpe?g|webp)$/i.test(f) && !/^avatar\./i.test(f));
  // pose.png, or pose-1.png, pose-2.png … (frames of a small loop)
  for (const name of [pose, 'neutral']) {
    const own = files.filter((x) => new RegExp(`^${name}(?:-\\d+)?\\.\\w+$`).test(x)).sort((a, b) => a.localeCompare(b, 'en', { numeric: true }));
    if (own.length) { if (name !== pose) warn.push(`${who}[${pose}] → ${name}`); return own.map((f) => path.join(dir, f)); }
  }
  if (!files.length) throw new Error(`no pictures in ${dir}`);
  warn.push(`${who}[${pose}] → ${files[0]}`);
  return [path.join(dir, files[0])];
}

const text = fs.readFileSync(input, 'utf8');
const post = input.endsWith('.json') ? JSON.parse(text) : parseScript(text);
const warn = [];
const avatar = (who) => { const f = ['avatar.png', 'avatar.jpg'].map((x) => path.join(castDir, who, x)).find((x) => fs.existsSync(x)); return f ? dataUrl(f) : ''; };
const POST = {
  series: post.series, handle: post.handle, end: post.end && { ...post.end, art: post.end.who ? dataUrl(pick(post.end.who, post.end.pose || 'neutral', warn)[0]) : '' },
  paper: fs.existsSync(path.join(castDir, 'paper.png')) ? dataUrl(path.join(castDir, 'paper.png')) : '',
  scenes: (post.scenes || []).map((s) => ({ art: s.art ? [dataUrl(s.art)] : pick(s.who, s.pose, warn).map(dataUrl), avatar: avatar(s.who), name: (post.cast || {})[s.who] || s.who, text: s.text })),
};
if (!POST.scenes.length) { console.error('no scenes: lines look like  designer[happy]: Done! Looks great.'); process.exit(2); }

const { chromium } = loadPlaywright();
const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const browser = await chromium.launch(fs.existsSync(chrome) ? { executablePath: chrome } : (fs.existsSync('/usr/bin/google-chrome') ? { executablePath: '/usr/bin/google-chrome' } : {}));
const page = await browser.newPage({ viewport: { width: 1080, height: 1350 }, deviceScaleFactor: 1 });
await page.addInitScript((p) => { window.POST = p; }, POST);
await page.goto('file://' + path.join(here, 'template.html'));
await page.evaluate(() => document.fonts.ready);
const total = await page.evaluate(() => window.DURATION);
const frames = Math.ceil((total + 0.8) * fps);   // 0.8 s still at the end

const mp4 = path.join(outDir, 'post.mp4');
const ff = spawn('ffmpeg', ['-y', '-loglevel', 'error', '-f', 'image2pipe', '-framerate', String(fps), '-i', '-',
  '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', mp4], { stdio: ['pipe', 'inherit', 'inherit'] });
const write = (buf) => new Promise((res) => (ff.stdin.write(buf) ? res() : ff.stdin.once('drain', res)));
for (let i = 0; i < frames; i++) {
  await page.evaluate((t) => window.seek(t), i / fps);
  await write(await page.screenshot({ type: 'jpeg', quality: 92 }));
}
ff.stdin.end();
await new Promise((res, rej) => ff.on('close', (c) => (c === 0 ? res() : rej(new Error('ffmpeg exit ' + c)))));

// cover = first scene fully in; sheet = each scene and the end card, fully in
const marks = await page.evaluate(() => { const out = []; let t = 0; const len = (s) => Math.min(4.6, Math.max(2.4, 1.5 + 0.06 * String(s.text || '').length));
  for (const s of window.POST.scenes) { out.push(t + len(s) - 0.15); t += len(s); } if (window.POST.end) out.push(window.DURATION - 0.1); return out; });
await page.evaluate((t) => window.seek(t), marks[0]);
await page.screenshot({ path: path.join(outDir, 'cover.png') });
const shots = [];
for (const t of marks) { await page.evaluate((x) => window.seek(x), t); shots.push(await page.screenshot({ type: 'png' })); }
const cols = Math.min(shots.length, 3), rows = Math.ceil(shots.length / cols), w = 360, h = 450;
const sheet = await browser.newPage({ viewport: { width: cols * w + (cols + 1) * 16, height: rows * h + (rows + 1) * 16 } });
await sheet.setContent(`<body style="margin:0;background:#e9e4dc;display:grid;grid-template-columns:repeat(${cols},${w}px);gap:16px;padding:16px">${shots.map((b) => `<img style="width:${w}px;height:${h}px;border-radius:12px" src="data:image/png;base64,${b.toString('base64')}">`).join('')}</body>`);
await sheet.screenshot({ path: path.join(outDir, 'sheet.png') });
await browser.close();
console.log(JSON.stringify({ video: mp4, cover: path.join(outDir, 'cover.png'), sheet: path.join(outDir, 'sheet.png'), seconds: Number((frames / fps).toFixed(1)), scenes: POST.scenes.length, fallbacks: warn }));
