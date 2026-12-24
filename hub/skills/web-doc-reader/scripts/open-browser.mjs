#!/usr/bin/env node
import os from 'node:os';
import path from 'node:path';
import http from 'node:http';
import { pathToFileURL } from 'node:url';

const PROFILE = process.env.WDR_PROFILE || path.join(os.homedir(), '.web-doc-reader', 'chrome-profile');
const argv = process.argv.slice(2);
const flag = (name, def) => {
  const i = argv.findIndex((a) => a === `--${name}` || a.startsWith(`--${name}=`));
  if (i < 0) return def;
  if (argv[i].includes('=')) return argv[i].split('=').slice(1).join('=');
  return argv[i + 1] ?? true;
};

const PORT = Number(flag('port', 9222)) || 9222;
const HEADLESS = argv.includes('--headless');
const IDLE_EXIT = Number(flag('idle-exit', 0)) || 0; // 分钟；0 = 不自动退出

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
  throw new Error('找不到 playwright，请先 npm i -g @playwright/test');
}

function hasActivePage(port) {
  return new Promise((resolve) => {
    const req = http.get({ host: '127.0.0.1', port, path: '/json/list', timeout: 800 }, (res) => {
      let body = '';
      res.on('data', (c) => { body += c; });
      res.on('end', () => {
        try {
          const list = JSON.parse(body);
          resolve(list.some((t) => t.type === 'page' && t.url && !t.url.startsWith('about:')));
        } catch { resolve(false); }
      });
    });
    req.on('error', () => resolve(false));
    req.on('timeout', () => { req.destroy(); resolve(false); });
  });
}

const { chromium } = await loadPlaywright();
const ctx = await chromium.launchPersistentContext(PROFILE, {
  channel: 'chrome',
  headless: HEADLESS,
  viewport: { width: 1440, height: 960 },
  locale: 'zh-CN',
  args: [`--remote-debugging-port=${PORT}`, '--disable-blink-features=AutomationControlled'],
});

if (!HEADLESS) {
  console.log(`浏览器已启动，profile: ${PROFILE}`);
  console.log(`调试端口: http://127.0.0.1:${PORT}`);
  console.log('首次使用请在这个窗口扫码登录；之后抓取会自动复用，无需再登录。');
  if (IDLE_EXIT) console.log(`${IDLE_EXIT} 分钟无活动会自动退出。`);
}

if (IDLE_EXIT > 0) {
  let idleSince = Date.now();
  setInterval(async () => {
    if (await hasActivePage(PORT)) { idleSince = Date.now(); return; }
    if (Date.now() - idleSince > IDLE_EXIT * 60000) {
      await ctx.close().catch(() => {});
      process.exit(0);
    }
  }, 60000).unref();
}

process.on('SIGINT', async () => { await ctx.close().catch(() => {}); process.exit(0); });
process.on('SIGTERM', async () => { await ctx.close().catch(() => {}); process.exit(0); });
await new Promise(() => {});