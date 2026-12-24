#!/usr/bin/env node
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import crypto from 'node:crypto';
import http from 'node:http';
import { spawn, spawnSync } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const EXTRACT_SRC = await fs.readFile(path.join(HERE, 'extract-inline.js'), 'utf8');
const PROFILE_DIR = process.env.WDR_PROFILE || path.join(os.homedir(), '.web-doc-reader', 'chrome-profile');
const BLOCKED = /(doubleclick|googletagmanager|google-analytics|googleadservices|hm\.baidu|cnzz|umeng|sentry\.io|hotjar|clarity\.ms|facebook\.net\/tr|scorecardresearch|adsystem|taboola|outbrain)/i;

function parseArgs(argv) {
  const o = { url: '', batch: '', out: '', cdp: 'auto', profile: '', headless: false, maxScroll: 40, waitLogin: 0, noImages: false, outline: false, withImages: false, chunk: 0, timeout: 45000, concurrency: 3, full: false, allImages: false, quiet: false };
  const rest = [];
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    const next = () => argv[++i];
    if (a === '--out') o.out = next();
    else if (a === '--batch') o.batch = next();
    else if (a === '--cdp') o.cdp = next();
    else if (a === '--profile') o.profile = next();
    else if (a === '--headless') o.headless = true;
    else if (a === '--max-scroll') o.maxScroll = Number(next()) || 40;
    else if (a === '--wait-login') o.waitLogin = Number(next()) || 120;
    else if (a === '--no-images') o.noImages = true;
    else if (a === '--outline') o.outline = true;
    else if (a === '--with-images') o.withImages = true;
    else if (a === '--chunk') o.chunk = Number(next()) || 0;
    else if (a === '--timeout') o.timeout = Number(next()) || 45000;
    else if (a === '--concurrency') o.concurrency = Number(next()) || 3;
    else if (a === '--full') o.full = true;
    else if (a === '--fresh') o.cdp = '';
    else if (a === '--all-images') o.allImages = true;
    else if (a === '--quiet') o.quiet = true;
    else if (a === '-h' || a === '--help') o.help = true;
    else rest.push(a);
  }
  o.url = rest[0] || '';
  if (o.outline && !o.withImages) o.noImages = true;
  return o;
}

async function loadPlaywright() {
  const candidates = [
    process.env.PLAYWRIGHT_MODULE,
    'playwright',
    '/opt/homebrew/lib/node_modules/@playwright/test/node_modules/playwright',
    '/usr/local/lib/node_modules/@playwright/test/node_modules/playwright',
    path.join(os.homedir(), '.npm-global/lib/node_modules/@playwright/test/node_modules/playwright'),
  ].filter(Boolean);
  for (const c of candidates) {
    try {
      if (c.startsWith('/')) return await import(pathToFileURL(path.join(c, 'index.mjs')).href);
      return await import(c);
    } catch { /* next */ }
  }
  throw new Error('找不到 playwright。运行 npm i -g @playwright/test 或设置 PLAYWRIGHT_MODULE 指向 playwright 目录');
}

function portOpen(port, timeout = 600) {
  return new Promise((resolve) => {
    const req = http.get({ host: '127.0.0.1', port, path: '/json/version', timeout }, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on('error', () => resolve(false));
    req.on('timeout', () => { req.destroy(); resolve(false); });
  });
}

// --fresh：先停掉常驻实例，再新起一个用完即走的浏览器
async function stopResident(port) {
  if (!(await portOpen(port))) return;
  spawnSync('pkill', ['-f', 'scripts/open-browser.mjs'], { stdio: 'ignore' });
  for (let i = 0; i < 25; i++) {
    if (!(await portOpen(port))) return;
    await new Promise((r) => setTimeout(r, 200));
  }
}

// --cdp auto：需要时才拉起常驻浏览器，之后一直复用；电脑重启后自然归零，不占开机资源
async function resolveCdp(o) {
  if (o.cdp !== 'auto') return o.cdp;
  const port = Number(process.env.WDR_CDP_PORT || 9222);
  if (await portOpen(port)) return `http://127.0.0.1:${port}`;
  const args = [path.join(HERE, 'open-browser.mjs'), `--port=${port}`, '--idle-exit=15'];
  if (o.headless && !o.waitLogin) args.push('--headless');
  const child = spawn(process.execPath, args, { detached: true, stdio: 'ignore' });
  child.unref();
  const deadline = Date.now() + 25000;
  while (Date.now() < deadline) {
    if (await portOpen(port)) return `http://127.0.0.1:${port}`;
    await new Promise((r) => setTimeout(r, 400));
  }
  throw new Error('常驻浏览器启动超时，可手动运行 open-browser.mjs 后重试');
}

async function launch(o) {
  const { chromium } = await loadPlaywright();
  if (o.cdp) {
    const browser = await chromium.connectOverCDP(o.cdp);
    const context = browser.contexts()[0] || (await browser.newContext());
    return { context, close: async () => { await browser.close().catch(() => {}); } };
  }
  const context = await chromium.launchPersistentContext(o.profile || PROFILE_DIR, {
    channel: 'chrome',
    headless: o.headless,
    viewport: { width: 1440, height: 960 },
    locale: 'zh-CN',
    args: ['--disable-blink-features=AutomationControlled'],
  });
  return { context, close: async () => { await context.close().catch(() => {}); } };
}

async function setUpPage(page, o) {
  if (o.full) return;
  await page.route('**/*', (route) => {
    const req = route.request();
    if (req.resourceType() === 'media') return route.abort();
    if (BLOCKED.test(req.url())) return route.abort();
    return route.continue();
  });
}

async function autoScroll(page, maxScroll) {
  return page.evaluate(async (max) => {
    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
    if (document.documentElement.scrollHeight <= window.innerHeight + 60) { await sleep(250); return; }
    let last = -1;
    let stable = 0;
    for (let i = 0; i < max; i++) {
      window.scrollBy(0, Math.round(window.innerHeight * 0.9));
      await sleep(100);
      const h = document.documentElement.scrollHeight;
      if (h === last) { if (++stable >= 2) break; } else { stable = 0; last = h; }
    }
    window.scrollTo(0, 0);
    await sleep(120);
    await Promise.all(Array.from(document.images).filter((i) => !i.complete).map((i) => new Promise((res) => {
      i.onload = i.onerror = res;
      setTimeout(res, 2500);
    })));
  }, maxScroll);
}

async function pickFrame(page) {
  const main = page.mainFrame();
  let best = main;
  let bestLen = 0;
  try { bestLen = await main.evaluate(() => (document.body ? document.body.innerText.length : 0)); } catch { /* ignore */ }
  for (const f of page.frames()) {
    if (f === main) continue;
    const u = f.url() || '';
    if (!u || u.startsWith('chrome-error://') || u.startsWith('about:') || u.startsWith('chrome-extension://') || u.startsWith('data:')) continue;
    try {
      const len = await f.evaluate(() => (document.body ? document.body.innerText.length : 0));
      if (len < 40) continue;
      if (bestLen > 0 && len < bestLen * 1.5) continue;
      bestLen = len;
      best = f;
    } catch { /* detached / cross-origin */ }
  }
  return best;
}

function extFrom(ct, url) {
  if (ct.includes('png')) return 'png';
  if (ct.includes('jpeg') || ct.includes('jpg')) return 'jpg';
  if (ct.includes('gif')) return 'gif';
  if (ct.includes('webp')) return 'webp';
  if (ct.includes('svg')) return 'svg';
  const m = url.match(/\.(png|jpe?g|gif|webp|svg)(\?|$)/i);
  return m ? m[1].toLowerCase().replace('jpeg', 'jpg') : 'png';
}

function imageInfo(buf) {
  if (buf.length > 24 && buf[0] === 0x89 && buf[1] === 0x50) return { type: 'png', w: buf.readUInt32BE(16), h: buf.readUInt32BE(20) };
  if (buf.length > 12 && buf[0] === 0x47 && buf[1] === 0x49 && buf[2] === 0x46) return { type: 'gif', w: buf.readUInt16LE(6), h: buf.readUInt16LE(8) };
  if (buf.length > 4 && buf[0] === 0xFF && buf[1] === 0xD8) {
    let i = 2;
    while (i < buf.length - 9) {
      if (buf[i] !== 0xFF) { i++; continue; }
      const m = buf[i + 1];
      if (m >= 0xC0 && m <= 0xCF && m !== 0xC4 && m !== 0xC8 && m !== 0xCC) return { type: 'jpg', w: buf.readUInt16BE(i + 7), h: buf.readUInt16BE(i + 5) };
      i += 2 + buf.readUInt16BE(i + 2);
    }
    return { type: 'jpg', w: 0, h: 0 };
  }
  if (buf.length > 12 && buf.slice(0, 4).toString() === 'RIFF' && buf.slice(8, 12).toString() === 'WEBP') return { type: 'webp', w: 0, h: 0 };
  const head = buf.slice(0, 200).toString();
  if (head.includes('<svg') || head.includes('<?xml')) return { type: 'svg', w: 0, h: 0 };
  return null;
}

async function saveOne(context, frame, page, img, dir, n) {
  const base = String(n).padStart(3, '0');
  if (img.canvas) {
    try {
      const p = path.join(dir, `${base}.png`);
      await frame.locator(`[data-wdr-canvas="${img.index}"]`).first().screenshot({ path: p, timeout: 8000 });
      return { file: `images/${base}.png`, buf: await fs.readFile(p) };
    } catch { return null; }
  }
  if (img.src.startsWith('data:')) {
    const m = img.src.match(/^data:image\/(\w+);base64,(.*)$/);
    if (!m) return null;
    const buf = Buffer.from(m[2], 'base64');
    const ext = m[1] === 'jpeg' ? 'jpg' : m[1];
    await fs.writeFile(path.join(dir, `${base}.${ext}`), buf);
    return { file: `images/${base}.${ext}`, buf };
  }
  try {
    if (img.src.startsWith('blob:')) throw new Error('blob');
    const resp = await context.request.get(img.src, { timeout: 15000, headers: { referer: page.url() } });
    if (!resp.ok()) throw new Error('http ' + resp.status());
    const ct = (resp.headers()['content-type'] || '').toLowerCase();
    if (ct && !ct.startsWith('image/')) throw new Error('not image');
    const buf = await resp.body();
    if (buf.length < 200) throw new Error('too small');
    const ext = extFrom(ct, img.src);
    await fs.writeFile(path.join(dir, `${base}.${ext}`), buf);
    return { file: `images/${base}.${ext}`, buf };
  } catch {
    try {
      const p = path.join(dir, `${base}.png`);
      await frame.locator(`[data-wdr-img="${img.index}"]`).first().screenshot({ path: p, timeout: 8000 });
      return { file: `images/${base}.png`, buf: await fs.readFile(p) };
    } catch { return null; }
  }
}

async function downloadImages(context, frame, page, list, imgDir, o) {
  await fs.mkdir(imgDir, { recursive: true });
  const targets = list.filter((im) => o.allImages || !im.tiny);
  const results = new Array(targets.length);
  let cursor = 0;
  const worker = async () => {
    while (cursor < targets.length) {
      const i = cursor++;
      results[i] = await saveOne(context, frame, page, targets[i], imgDir, i + 1);
    }
  };
  await Promise.all(Array.from({ length: Math.min(6, targets.length) }, worker));
  return results.map((r, i) => (r ? { index: targets[i].index, ...r } : null)).filter(Boolean);
}

function buildOutline(md) {
  const lines = md.split('\n');
  const heads = [];
  for (const line of lines) {
    const m = line.match(/^(#{1,6})\s+(.+)$/);
    if (m) heads.push({ level: m[1].length, text: m[2].trim() });
  }
  return heads;
}

async function writeChunks(dir, md, size) {
  const parts = [];
  let cur = '';
  for (const block of md.split(/\n{2,}/)) {
    if (cur.length + block.length > size && cur) { parts.push(cur); cur = ''; }
    cur += (cur ? '\n\n' : '') + block;
  }
  if (cur) parts.push(cur);
  const out = path.join(dir, 'chunks');
  await fs.mkdir(out, { recursive: true });
  for (let i = 0; i < parts.length; i++) {
    await fs.writeFile(path.join(out, `${String(i + 1).padStart(2, '0')}.md`), parts[i] + '\n', 'utf8');
  }
  return parts.length;
}

async function processDoc(context, rawUrl, o) {
  const t0 = Date.now();
  const url = /^[a-z][a-z0-9+.-]*:/i.test(rawUrl) ? rawUrl : 'https://' + rawUrl;
  const page = await context.newPage();
  await setUpPage(page, o);
  try {
    const resp = await page.goto(url, { waitUntil: 'domcontentloaded', timeout: o.timeout });
    if (process.env.WDR_DEBUG) console.error('DBG goto', resp && resp.status(), page.url(), await page.title());
    await Promise.race([
      page.waitForLoadState('networkidle').catch(() => {}),
      page.waitForTimeout(1500),
    ]);

    if (/\.pdf($|\?)/i.test(page.url())) {
      return { url, error: 'PDF 链接：浏览器内是 PDF 阅读器，请改用 pdf skill' };
    }

    if (o.waitLogin) {
      const deadline = Date.now() + o.waitLogin * 1000;
      while (Date.now() < deadline) {
        const txt = await page.evaluate(() => (document.body ? document.body.innerText.slice(0, 4000) : '')).catch(() => '');
        if (!/扫码登录|请登录|登录后查看|Sign in/i.test(txt)) break;
        if (!o.quiet) console.log('等待登录…请在打开的浏览器里完成登录');
        await page.waitForTimeout(2500);
      }
    }

    // 编辑器类应用（钉钉/飞书/语雀）正文是异步渲染的，主框架没内容时等有内容的 frame 出现
    const mainLen0 = await page.evaluate(() => (document.body ? document.body.innerText.length : 0)).catch(() => 0);
    if (mainLen0 < 1500) {
      const deadline = Date.now() + 20000;
      let lastBest = -1;
      let stable = 0;
      while (Date.now() < deadline) {
        let best = 0;
        for (const f of page.frames()) {
          const u = f.url() || '';
          if (!u || u.startsWith('about:') || u.startsWith('chrome-error://') || u.startsWith('chrome-extension://')) continue;
          try {
            const l = await f.evaluate(() => (document.body ? document.body.innerText.length : 0));
            if (l > best) best = l;
          } catch { /* detached */ }
        }
        if (best > 300) break;
        if (best === lastBest) { if (++stable >= 3) break; } else stable = 0;
        lastBest = best;
        await page.waitForTimeout(400);
      }
    }

    await autoScroll(page, o.maxScroll);
    if (process.env.WDR_DEBUG) console.error('DBG afterScroll', page.url(), await page.title());
    const frame = await pickFrame(page);
    if (process.env.WDR_DEBUG) console.error('DBG frame', frame.url(), 'main?', frame === page.mainFrame());
    let result = await frame.evaluate(EXTRACT_SRC);
    if (frame !== page.mainFrame()) result.warnings = result.warnings.filter((w) => !w.includes('iframe'));

    // 虚拟滚动编辑器（钉钉/语雀仓颉、部分 Notion 模板）只挂可见段落，需边滚边累计
    const captureVirtualized = async (fr) => {
      const probe = await fr.evaluate(() => {
        const sc = Array.from(document.querySelectorAll('*')).find((e) => e.scrollHeight > e.clientHeight + 200 && e.clientHeight > 200);
        if (sc) sc.setAttribute('data-wdr-scroller', '1');
        return { cangjie: !!document.querySelector('[data-cangjie-content]'), sh: sc ? sc.scrollHeight : 0, ch: sc ? sc.clientHeight : 0 };
      }).catch(() => null);
      if (!probe || !probe.cangjie) return null;
      const srcMap = new Map();
      const allImages = [];
      const seen = new Map();
      let seq = 0;
      let steps = 0;
      let missingImgs = 0;
      let lastState = { sh: probe.sh || 0, ch: probe.ch || 800, top: 0 };

      const captureAt = async (top) => {
        await fr.evaluate((t) => {
          const sc = document.querySelector('[data-wdr-scroller]') || Array.from(document.querySelectorAll('*')).find((e) => e.scrollHeight > e.clientHeight + 200 && e.clientHeight > 200);
          if (sc) sc.scrollTop = t; else window.scrollTo(0, t);
        }, top).catch(() => {});
        await fr.waitForTimeout(300);
        const snap = await fr.evaluate(EXTRACT_SRC).catch(() => null);
        if (snap) {
          const source = Array.isArray(snap.blocks) && snap.blocks.length ? snap.blocks : [{ y: 0, md: snap.markdown, imgs: snap.images }];
          for (const b of source) {
            const imgs = Array.isArray(b.imgs) ? b.imgs : (snap.images || []);
            const body = (b.md || '').replace(/!\[([^\]]*)\]\(WDRIMG_(\d+)\)/g, (m, alt, d) => {
              const im = imgs[Number(d)];
              if (!im || !im.src) { missingImgs++; return `![${alt}](WDRIMG_MISSING)`; }
              if (!srcMap.has(im.src)) { const idx = allImages.length; srcMap.set(im.src, idx); allImages.push({ ...im, index: idx }); }
              return `![${alt}](WDRIMG_${srcMap.get(im.src)})`;
            }).trim();
            if (!body) continue;
            const dedupeKey = b.key ? 'k:' + b.key : 't:' + body.replace(/\s+/g, ' ').trim();
            const prev = seen.get(dedupeKey);
            const top0 = typeof b.top === 'number' ? b.top : (b.y || 0);
            const height = b.height || 0;
            if (!prev) {
              seen.set(dedupeKey, { order: seq++, md: body, top: top0, height, imgs: (imgs || []).length });
            } else {
              // 稳定优先：首次渲染的版本为准；只有图片更全或补回缺失地址时才替换
              const richer = (imgs || []).length > prev.imgs;
              if (richer || (prev.md.includes('WDRIMG_MISSING') && !body.includes('WDRIMG_MISSING'))) {
                prev.md = body;
                prev.imgs = (imgs || []).length;
              }
              if (height > prev.height) { prev.height = height; prev.top = top0; }
            }
          }
        }
        const st = await fr.evaluate(() => {
          const sc = document.querySelector('[data-wdr-scroller]');
          return {
            sh: sc ? sc.scrollHeight : document.documentElement.scrollHeight,
            ch: sc ? sc.clientHeight : window.innerHeight,
            top: sc ? sc.scrollTop : window.scrollY,
          };
        }).catch(() => null);
        if (st) lastState = st;
        return st;
      };

      // 以“实际到过的滚动区间”衡量覆盖，不依赖块布局高度（虚拟列表高度会跳动）
      const visited = [];
      const coverageOf = () => {
        const ch = lastState.ch || 800;
        const total = Math.max(lastState.sh || 1, 1);
        const spans = [...new Set(visited)].sort((a, b) => a - b).map((t) => [t, Math.min(t + ch, total)]);
        const gaps = [];
        let covered = 0;
        let end = 0;
        for (const [s, e] of spans) {
          if (s > end + 24) gaps.push([end, s]);
          const start = Math.max(s, end);
          if (e > start) covered += e - start;
          end = Math.max(end, e);
        }
        if (end < total - 24) gaps.push([end, total]);
        return { ratio: Math.min(1, covered / total), gaps };
      };

      let y = 0;
      let idle = 0;
      let lastSize = 0;
      for (let i = 0; i < 150; i++) {
        const st = await captureAt(y);
        steps = i + 1;
        if (!st) break;
        visited.push(st.top);
        const atBottom = st.top + st.ch >= st.sh - 24;
        if (atBottom && seen.size === lastSize) { if (++idle >= 3) break; } else idle = 0;
        lastSize = seen.size;
        y = Math.min(st.top + Math.round(st.ch * 0.4), Math.max(st.sh - st.ch, 0));
      }

      // 覆盖空洞补抓：任何未覆盖的纵向区间都回去补一次，直到覆盖率 ≥ 98.5%
      let cov = coverageOf();
      for (let pass = 0; pass < 3 && cov.ratio < 0.985 && cov.gaps.length; pass++) {
        const targets = cov.gaps.slice(0, 8).map(([s]) => Math.max(0, s - 120));
        for (const t of targets) {
          await captureAt(t);
          visited.push(t);
          steps++;
        }
        cov = coverageOf();
      }

      await fr.evaluate(() => {
        const sc = document.querySelector('[data-wdr-scroller]');
        if (sc) sc.scrollTop = 0;
      }).catch(() => {});
      if (!seen.size) return null;
      const merged = [...seen.values()].sort((a, b) => a.order - b.order).map((v) => v.md).join('\n\n');
      return { markdown: merged, images: allImages, steps, coverage: cov, missingImgs };
    };

    const progressive = await captureVirtualized(frame);
    if (progressive) {
      result.markdown = progressive.markdown;
      result.images = progressive.images;
      result.stats = { ...result.stats, chars: progressive.markdown.length, images: progressive.images.length };
      result.warnings = result.warnings.filter((w) => !w.includes('正文提取不足'));
      result.coverage = { ...result.coverage, ratio: progressive.coverage.ratio, progressive: true, steps: progressive.steps, gaps: progressive.coverage.gaps.length };
      if (progressive.coverage.ratio < 0.985) result.warnings.push(`滚动覆盖不足 ${Math.round(progressive.coverage.ratio * 100)}%，存在未抓取区间`);
      if (progressive.missingImgs) result.warnings.push(`有 ${progressive.missingImgs} 处图片未取到地址`);
      if (process.env.WDR_DEBUG) console.error('DBG progressive steps', progressive.steps, 'chars', progressive.markdown.length, 'coverage', progressive.coverage.ratio);
    }

    const cleanText = (s) => String(s || '').replace(/[\u200b-\u200f\u2060-\u206f\ufeff\u00ad]/g, '').replace(/\s+/g, ' ').trim();
    result.title = cleanText(result.title) || 'doc';

    const slug = (result.title || 'doc').replace(/[\\/:*?"<>|\s]+/g, '-').slice(0, 60);
    const d = new Date();
    const pad = (n) => String(n).padStart(2, '0');
    const stamp = `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
    const dir = o.out ? (o.batch ? path.join(o.out, `${slug}-${stamp}`) : o.out) : path.join(os.tmpdir(), 'web-doc-reader', `${slug}-${stamp}`);
    await fs.mkdir(dir, { recursive: true });

    let saved = [];
    if (!o.noImages && result.images.length) {
      saved = await downloadImages(context, frame, page, result.images, path.join(dir, 'images'), o);
    }

    let md = result.markdown;
    const titleRe = new RegExp('^#{1,2}\\s+' + result.title.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '\\s*\\n+');
    md = md.replace(titleRe, '');
    const blocks = md.split(/\n{2,}/);
    const linkOnly = blocks.map((b) => /^\[[^\]]*\]\([^)]*\)$/.test(b.trim()));
    md = blocks.filter((b, i) => !(linkOnly[i] && (linkOnly[i - 1] || linkOnly[i + 1]))).join('\n\n');

    // ASCII 流程图在不同快照里可能是 pre 也可能是普通段落，做归一化保证多次抓取结果一致
    const ART = /[│┌└├┬┴─↑↓←→]/;
    const squash = (l) => l.replace(/[ ]{2,}/g, ' ').replace(/\s+$/, '');
    md = md.replace(/```[^\n]*\n([\s\S]*?)```/g, (m, inner) => {
      const lines = inner.split('\n');
      if (lines.filter((l) => ART.test(l)).length >= 2) return '```\n' + lines.map(squash).join('\n').replace(/\n+$/, '') + '\n```';
      return m;
    });
    md = md.split(/\n{2,}/).map((block) => {
      if (block.trim().startsWith('```')) return block;
      const lines = block.split('\n');
      if (lines.filter((l) => ART.test(l)).length >= 2) return '```\n' + lines.map(squash).join('\n') + '\n```';
      return block;
    }).join('\n\n');
    for (const s of saved) md = md.replaceAll(`WDRIMG_${s.index}`, s.file);
    let missingRefs = 0;
    md = md.replace(/!\[([^\]]*)\]\(WDRIMG_MISSING\)/g, (m, alt) => { missingRefs++; return `> 〔图片缺失：${alt || '未取到地址'}〕`; });
    md = md.replace(/WDRIMG_\d+/g, '').replace(/WDRCANVAS_\d+/g, '').replace(/\n{3,}/g, '\n\n').trim();

    result.stats.tables = (md.match(/^\|\s*-{3}/gm) || []).length;
    result.stats.codeBlocks = Math.floor((md.match(/^```/gm) || []).length / 2);
    result.stats.chars = md.length;

    const head = `# ${result.title}\n\n> 来源: ${result.url}\n> 抓取: ${new Date().toLocaleString('zh-CN')}\n\n`;
    await fs.writeFile(path.join(dir, 'article.md'), head + md + '\n', 'utf8');

    const hashes = new Map();
    let dupImages = 0;
    let invalidImages = 0;
    let tinyImages = 0;
    const imgDetail = [];
    for (const s of saved) {
      const info = imageInfo(s.buf);
      if (!info) { invalidImages++; imgDetail.push({ file: s.file, status: 'invalid' }); continue; }
      if (info.w && info.h && info.w < 32 && info.h < 32) tinyImages++;
      const h = crypto.createHash('md5').update(s.buf).digest('hex');
      if (hashes.has(h)) dupImages++;
      else hashes.set(h, s.file);
      imgDetail.push({ file: s.file, type: info.type, w: info.w, h: info.h, bytes: s.buf.length });
    }

    const checks = [];
    const cov = result.coverage || { ratio: 1 };
    const skippedTiny = o.noImages || o.allImages ? 0 : result.images.filter((im) => im.tiny).length;
    if (cov.progressive) {
      checks.push({ name: '滚动覆盖', ok: cov.ratio >= 0.985, value: `${Math.round(cov.ratio * 100)}%（${cov.steps} 次抓取，${cov.gaps || 0} 处空洞）`, warn: cov.ratio < 1 && cov.ratio >= 0.985 });
    } else {
      checks.push({ name: '正文覆盖率', ok: cov.ratio >= 0.5, value: `${Math.round(cov.ratio * 100)}% (${cov.rootChars}/${cov.maxBlock} 字，占页面 ${Math.round((cov.rootChars / (cov.bodyChars || 1)) * 100)}%)`, warn: cov.ratio < 0.6 && cov.ratio >= 0.5 });
    }
    checks.push({ name: '图片完整', ok: invalidImages === 0 && missingRefs === 0 && (o.noImages || saved.length + skippedTiny === result.images.length), value: `${saved.length}/${result.images.length} 张${skippedTiny ? `（跳过 ${skippedTiny} 张 <16px 图标）` : ''}${missingRefs ? `，${missingRefs} 处地址缺失` : ''}，无效 ${invalidImages}` });
    checks.push({ name: '图片去重', ok: dupImages === 0, value: `${dupImages} 组重复` });
    checks.push({ name: '正文非空', ok: md.length >= 40, value: `${md.length} 字` });
    if (tinyImages) checks.push({ name: '小图标', ok: true, value: `${tinyImages} 张 <32px（多为图标/装饰）`, warn: true });

    const chunkCount = o.chunk ? await writeChunks(dir, head + md, o.chunk) : 0;
    await fs.writeFile(path.join(dir, 'meta.json'), JSON.stringify({
      url: result.url, title: result.title, root: result.root, stats: result.stats,
      coverage: result.coverage, checks, images: imgDetail, savedImages: saved.map((s) => s.file),
      chunks: chunkCount, warnings: result.warnings, elapsedMs: Date.now() - t0,
    }, null, 2), 'utf8');

    return { url, title: result.title, dir, stats: result.stats, coverage: cov, checks, warnings: result.warnings, images: imgDetail, chunks: chunkCount, ms: Date.now() - t0 };
  } finally {
    await page.close().catch(() => {});
  }
}

function printReport(r, o) {
  if (r.error) { console.log(`✗ ${r.url}\n  ${r.error}`); return; }
  console.log(`\n✓ ${r.title}`);
  console.log(`  ${r.dir}`);
  console.log(`  正文 ${r.stats.chars} 字 | 图 ${r.images.length}/${r.stats.images} | 表 ${r.stats.tables} | 代码 ${r.stats.codeBlocks} | 用时 ${(r.ms / 1000).toFixed(1)}s`);
  for (const c of r.checks) {
    const mark = !c.ok ? '✗' : c.warn ? '!' : '✓';
    console.log(`  ${mark} ${c.name}: ${c.value}`);
  }
  if (r.warnings.length) console.log('  警告: ' + r.warnings.join('；'));
  if (r.chunks) console.log(`  已分块: chunks/ 共 ${r.chunks} 个文件`);
}

async function main() {
  const o = parseArgs(process.argv.slice(2));
  if (o.help || (!o.url && !o.batch)) {
    console.log(`用法: node read-doc.mjs <url> [选项]   或   --batch <url列表文件>

  --out <dir>          输出根目录（默认 /tmp/web-doc-reader/<标题>-<时间>）
  --headless           无头模式（已登录后再用）
  --profile <dir>      浏览器 profile（默认 ~/.web-doc-reader/chrome-profile）
  --cdp <url|auto>     默认 auto：需要时自动拉起常驻浏览器并复用，闲置 15 分钟自动退出
  --cdp <真实地址>     接管指定调试端口的 Chrome
  --fresh              不用常驻浏览器，每次新起一个（用完即走）
  --max-scroll <n>     最大滚动次数（触发懒加载），默认 40
  --wait-login <秒>    检测到登录页时等待人工登录的秒数
  --no-images          只取文字（最快）
  --outline            只输出标题大纲，不下载图片（先看结构再决定读哪段）
  --with-images        配合 --outline 时仍下载图片
  --chunk <字数>       把正文切成约 N 字一块，写入 chunks/
  --batch <file>       批量读，每行一个 URL
  --concurrency <n>    批量并发数，默认 3
  --timeout <ms>       页面加载超时，默认 45000
  --full               关闭广告/视频资源拦截（页面异常时用）
  --all-images         连小于 16px 的图标也下载

效率建议：先 --outline --no-images 看结构，再按需 --chunk 分段读；多篇文档用 --batch。`);
    process.exit(o.url || o.batch ? 0 : 1);
  }

  if (o.cdp === '') await stopResident(Number(process.env.WDR_CDP_PORT || 9222));
  o.cdp = await resolveCdp(o);
  let launched;
  try {
    launched = await launch(o);
  } catch (e) {
    if (/ProcessSingleton|SingletonLock|already running|profile.*in use/i.test(e.message)) {
      throw new Error('浏览器 profile 被占用：改用默认的 --cdp auto 复用常驻实例，或先关闭正在使用该 profile 的浏览器窗口');
    }
    throw e;
  }
  const { context, close } = launched;
  try {
    if (o.batch) {
      const urls = (await fs.readFile(o.batch, 'utf8')).split('\n').map((s) => s.trim()).filter((s) => s && !s.startsWith('#'));
      const results = new Array(urls.length);
      let cursor = 0;
      const worker = async () => {
        while (cursor < urls.length) {
          const i = cursor++;
          results[i] = await processDoc(context, urls[i], o).catch((e) => ({ url: urls[i], error: e.message }));
          printReport(results[i], o);
        }
      };
      await Promise.all(Array.from({ length: Math.min(o.concurrency, urls.length) }, worker));
      const ok = results.filter((r) => !r.error).length;
      console.log(`\n批量完成: ${ok}/${urls.length} 成功`);
      return;
    }
    const r = await processDoc(context, o.url, o);
    printReport(r, o);
    if (r.error) process.exitCode = 1;
    if (o.outline && !r.error) {
      const md = await fs.readFile(path.join(r.dir, 'article.md'), 'utf8');
      const heads = buildOutline(md);
      console.log('\n大纲:');
      for (const h of heads) console.log('  ' + '  '.repeat(h.level - 1) + '#'.repeat(h.level) + ' ' + h.text);
    }
  } finally {
    await close();
  }
}

main().catch((e) => { console.error('失败:', e.message); process.exit(1); });