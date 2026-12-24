(() => {
  const SITE_RULES = [
    { re: /(^|\.)dingtalk\.com$/, sel: ['.doc-content', '[class*="doc-content"]', '[class*="docContent"]', '.ProseMirror', '[data-testid*="doc-content"]'] },
    { re: /(^|\.)(feishu\.cn|larksuite\.com|larkoffice\.com)$/, sel: ['.docx-page-block', '.page-main-content', '[data-page-id] .docx-content', '.doc-content'] },
    { re: /(^|\.)notion\.(so|site)$/, sel: ['.notion-page-content', '.notion-frame .notion-scroller'] },
    { re: /(^|\.)yuque\.com$/, sel: ['.lake-content', '.ne-viewer-body', '.yuque-doc-content'] },
    { re: /(^|\.)(qq\.com|docs\.qq\.com)$/, sel: ['.ql-editor', '.docs-editor-container', '.doc-content'] },
    { re: /(^|\.)google\.com$/, sel: ['#docs-editor-container', '.kix-page', '.kix-appview-editor'] },
    { re: /(^|\.)atlassian\.net$/, sel: ['#main-content', '.ak-renderer-document'] },
    { re: /(^|\.)(shimo\.im|wps\.cn|kdocs\.cn)$/, sel: ['.doc-content', '.editor-content', '.ql-editor'] },
    { re: /(^|\.)mp\.weixin\.qq\.com$/, sel: ['#js_content', '.rich_media_content'] },
    { re: /(^|\.)(zhi\.hu\.com|zhihu\.com)$/, sel: ['.Post-RichText', '.RichText'] },
    { re: /(^|\.)(csdn\.net|juejin\.cn|cnblogs\.com|segmentfault\.com|jianshu\.com|ruanyifeng\.com|runoob\.com)$/, sel: ['#content_views', '.article-intro', '#content', '.article-content', '.markdown-body', '#cnblogs_post_body'] },
  ];

  const SKIP_TAGS = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'LINK', 'META', 'BUTTON', 'INPUT', 'SELECT', 'TEXTAREA', 'VIDEO', 'AUDIO', 'IFRAME', 'OBJECT', 'EMBED', 'FORM', 'PROGRESS', 'TEMPLATE']);
  const BLOCK_TAGS = new Set(['DIV', 'SECTION', 'ARTICLE', 'MAIN', 'HEADER', 'FOOTER', 'FIGURE', 'FIGCAPTION', 'DETAILS', 'SUMMARY', 'DL', 'DT', 'DD']);

  const warnings = [];
  const images = [];
  const imageIndexBySrc = new Map();
  let tableCount = 0;
  let codeCount = 0;

  const textLen = (el) => (el.innerText || '').trim().length;
  const linkLen = (el) => {
    let n = 0;
    el.querySelectorAll('a').forEach((a) => { n += (a.innerText || '').length; });
    return n;
  };

  function isHidden(el) {
    if (el.hidden) return true;
    if (el.getAttribute('aria-hidden') === 'true') return true;
    const inline = (el.getAttribute('style') || '').toLowerCase();
    if (inline.includes('display:none') || inline.includes('display: none') || inline.includes('visibility:hidden')) return true;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || cs.visibility === 'collapse') return true;
    if (parseFloat(cs.opacity) === 0) return true;
    return false;
  }

  function isWatermark(el) {
    const sig = ((el.className && el.className.toString()) || '') + ' ' + (el.id || '') + ' ' + (el.getAttribute('data-testid') || '');
    return /watermark|water-mark|水印/i.test(sig);
  }

  // 绝对定位布局（部分编辑器/画布页）按视觉坐标排序，避免 DOM 顺序与阅读顺序不一致
  function visualOrder(children) {
    if (children.some((c) => c.nodeType !== 1)) return children;
    const positioned = children.filter((c) => {
      const p = getComputedStyle(c).position;
      return p === 'absolute' || p === 'fixed';
    });
    if (positioned.length < children.length * 0.5 || positioned.length < 2) return children;
    return children.slice().sort((a, b) => {
      const ra = a.getBoundingClientRect();
      const rb = b.getBoundingClientRect();
      return Math.abs(ra.top - rb.top) > 8 ? ra.top - rb.top : ra.left - rb.left;
    });
  }

  function pickRoot() {
    for (const rule of SITE_RULES) {
      if (!rule.re.test(location.hostname)) continue;
      for (const sel of rule.sel) {
        for (const el of document.querySelectorAll(sel)) {
          if (textLen(el) > 100) return { el, how: 'site:' + sel };
        }
      }
    }
    const explicit = ['article', '[role="main"]', 'main', '.markdown-body', '.ProseMirror', '.doc-content', '#content', '.content', '.post', '.article'];
    for (const sel of explicit) {
      for (const el of document.querySelectorAll(sel)) {
        if (textLen(el) > 60) return { el, how: 'generic:' + sel };
      }
    }
    let maxLen = 0;
    const nodes = Array.from(document.querySelectorAll('div,section,article,main,td')).filter((el) => !el.closest('nav,header,footer,aside'));
    for (const el of nodes) {
      const len = textLen(el);
      if (len > maxLen) maxLen = len;
    }
    if (maxLen < 120) return { el: document.body, how: 'body' };
    const threshold = maxLen * 0.9;
    let best = null;
    let bestScore = 0;
    for (const el of nodes) {
      const len = textLen(el);
      if (len < threshold) continue;
      const score = len - 3 * linkLen(el) + el.querySelectorAll('p,img,li,pre,table').length * 5;
      const depth = el.querySelectorAll('*').length;
      const adjusted = score / (1 + depth / 500);
      if (adjusted > bestScore) { bestScore = adjusted; best = el; }
    }
    if (best) return { el: best, how: 'scored' };
    return { el: document.body, how: 'body' };
  }

  const esc = (t) => t.replace(/\|/g, '\\|');
  const norm = (s) => s.replace(/\u00a0/g, ' ').replace(/[ \t]+/g, ' ').replace(/ *\n */g, '\n');

  function collectImage(el) {
    const src = el.currentSrc || el.getAttribute('src') || el.getAttribute('data-src') || el.getAttribute('data-original') || el.getAttribute('data-lazy-src') || '';
    if (!src) return null;
    let abs = src;
    try { abs = new URL(src, location.href).href; } catch (e) { return null; }
    if (abs.startsWith('data:image/svg') || /1x1|pixel|blank\.gif|spacer/i.test(abs)) return null;
    const alt = el.getAttribute('alt') || '';
    const seen = imageIndexBySrc.get(abs);
    if (seen !== undefined) return `![${alt || 'image-' + (seen + 1)}](WDRIMG_${seen})`;
    const idx = images.length;
    const w = el.naturalWidth || el.width || 0;
    const h = el.naturalHeight || el.height || 0;
    images.push({ index: idx, src: abs, alt, width: w, height: h, tiny: (w > 0 && w < 16 && h > 0 && h < 16) });
    imageIndexBySrc.set(abs, idx);
    el.setAttribute('data-wdr-img', String(idx));
    return `![${alt || 'image-' + (idx + 1)}](WDRIMG_${idx})`;
  }

  function renderTable(tbl) {
    tableCount++;
    const rows = [];
    const occupied = [];
    for (const tr of tbl.querySelectorAll('tr')) {
      const cells = [];
      let ci = 0;
      for (const cell of tr.children) {
        if (cell.tagName !== 'TD' && cell.tagName !== 'TH') continue;
        while (occupied.some((o) => o.r === rows.length && o.c === ci)) ci++;
        const text = norm(cell.innerText || '').replace(/\n+/g, ' ').trim();
        const rowspan = parseInt(cell.getAttribute('rowspan') || '1', 10);
        const colspan = parseInt(cell.getAttribute('colspan') || '1', 10);
        for (let r = 0; r < rowspan; r++) for (let c = 0; c < colspan; c++) occupied.push({ r: rows.length + r, c: ci + c });
        cells.push(esc(text));
        for (let c = 1; c < colspan; c++) cells.push('');
        ci += colspan;
      }
      rows.push(cells);
    }
    if (!rows.length) return '';
    const width = Math.max(...rows.map((r) => r.length));
    const pad = (r) => { const c = r.slice(); while (c.length < width) c.push(''); return c; };
    const head = pad(rows[0]);
    const sep = head.map(() => '---');
    const body = rows.slice(1).map(pad);
    const lines = [`| ${head.join(' | ')} |`, `| ${sep.join(' | ')} |`];
    body.forEach((r) => lines.push(`| ${r.join(' | ')} |`));
    return '\n\n' + lines.join('\n') + '\n\n';
  }

  function render(node, ctx) {
    if (node.nodeType === 3) return norm(node.nodeValue);
    if (node.nodeType !== 1) return '';
    const el = node;
    const tag = el.tagName;
    if (SKIP_TAGS.has(tag)) return '';
    if (isHidden(el) || isWatermark(el)) return '';
    const inner = () => {
      const kids = visualOrder(Array.from(el.childNodes));
      return kids.map((c) => render(c, ctx)).join('');
    };

    switch (tag) {
      case 'H1': case 'H2': case 'H3': case 'H4': case 'H5': case 'H6': {
        const level = Number(tag[1]);
        const t = norm(inner()).replace(/\n+/g, ' ').trim();
        return t ? `\n\n${'#'.repeat(level)} ${t}\n\n` : '';
      }
      case 'P':
        return '\n\n' + inner() + '\n\n';
      case 'BR': return '\n';
      case 'HR': return '\n\n---\n\n';
      case 'STRONG': case 'B': { const t = inner(); return t.trim() ? `**${t.trim()}**` : ''; }
      case 'EM': case 'I': { const t = inner(); return t.trim() ? `*${t.trim()}*` : ''; }
      case 'DEL': case 'S': { const t = inner(); return t.trim() ? `~~${t.trim()}~~` : ''; }
      case 'CODE': return inner().replace(/`/g, '');
      case 'PRE': {
        codeCount++;
        const code = (el.innerText || '').replace(/\n+$/, '');
        const cls = (el.querySelector('code') && el.querySelector('code').className) || el.className || '';
        const m = String(cls).match(/language-([\w+-]+)/);
        return `\n\n\`\`\`${m ? m[1] : ''}\n${code}\n\`\`\`\n\n`;
      }
      case 'A': {
        const href = el.getAttribute('href') || '';
        const t = norm(inner()).trim();
        if (!t) return '';
        if (!href || href.startsWith('javascript:') || href.startsWith('#')) return t;
        let abs = href;
        try { abs = new URL(href, location.href).href; } catch (e) { return t; }
        return `[${t}](${abs})`;
      }
      case 'IMG': return collectImage(el) || '';
      case 'PICTURE': {
        const img = el.querySelector('img');
        return img ? (collectImage(img) || '') : '';
      }
      case 'FIGURE': return '\n\n' + inner() + '\n\n';
      case 'UL': case 'OL': {
        const ordered = tag === 'OL';
        let i = 1;
        const parts = [];
        for (const li of el.children) {
          if (li.tagName !== 'LI') { parts.push(render(li, ctx)); continue; }
          const bullet = ordered ? `${i++}.` : '-';
          const body = norm(render(li, { ...ctx, list: (ctx.list || 0) + 1 })).trim().replace(/\n{2,}/g, '\n');
          const indent = '  '.repeat(ctx.list || 0);
          const lines = body.split('\n');
          parts.push(indent + bullet + ' ' + lines[0] + lines.slice(1).map((l) => '\n' + indent + '  ' + l).join(''));
        }
        return '\n\n' + parts.join('\n') + '\n\n';
      }
      case 'LI': return inner();
      case 'BLOCKQUOTE': {
        const t = norm(inner()).trim();
        return t ? '\n\n' + t.split('\n').map((l) => '> ' + l).join('\n') + '\n\n' : '';
      }
      case 'TABLE': return renderTable(el);
      case 'CANVAS': {
        const idx = images.length;
        images.push({ index: idx, src: '', alt: 'canvas', width: el.width, height: el.height, canvas: true });
        el.setAttribute('data-wdr-canvas', String(idx));
        warnings.push('检测到 canvas 绘制的正文/图片，需改用元素截图方案');
        return `\n\n![canvas-${idx + 1}](WDRCANVAS_${idx})\n\n`;
      }
      case 'SVG': {
        if (el.clientWidth > 200 && el.clientHeight > 100) warnings.push('存在大尺寸 inline SVG（可能是图表），当前按图标跳过');
        return '';
      }
      default:
        if (BLOCK_TAGS.has(tag)) {
          if (tag !== 'FIGURE' && tag !== 'FIGCAPTION') {
            const len = (el.innerText || '').trim().length;
            const links = linkLen(el);
            if (len > 40 && links / len > 0.75 && !el.querySelector('p,pre,table,img,li')) return '';
          }
          const t = inner();
          return t.trim() ? '\n\n' + t + '\n\n' : '';
        }
        return inner();
    }
  }

  const rootInfo = pickRoot();
  let md = render(rootInfo.el, { list: 0 });
  md = md.replace(/\u00a0/g, ' ').replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();

  // 逐块抓取（含文档内绝对纵坐标），供虚拟滚动文档跨视口合并、去重、排序
  const blocks = [];
  try {
    const scEl = document.querySelector('[data-wdr-scroller]') || Array.from(document.querySelectorAll('*')).find((e) => e.scrollHeight > e.clientHeight + 200 && e.clientHeight > 200);
    const scRect = scEl ? scEl.getBoundingClientRect() : null;
    const base = scEl ? scEl.scrollTop : window.scrollY;
    // 仓颉编辑器每个段落块都有稳定的 data-block-uuid，是跨视口合并的最佳主键
    const uuidEls = Array.from(rootInfo.el.querySelectorAll('[data-block-uuid]'));
    const outerBlocks = uuidEls.filter((e) => !(e.parentElement && e.parentElement.closest('[data-block-uuid]')));

    // 每个块只记录自己渲染出的图片，并把占位符改写成块内局部索引，跨快照合并不再错位
    const makeBlock = (el, key) => {
      const cm = render(el, { list: 0 }).trim();
      if (!cm) return null;
      const used = [...new Set([...cm.matchAll(/WDRIMG_(\d+)/g)].map((m) => Number(m[1])))];
      const imgs = used.map((gi) => {
        const im = images[gi] || {};
        return { gi, src: im.src || '', alt: im.alt || '', canvas: !!im.canvas, tiny: !!im.tiny, width: im.width || 0, height: im.height || 0 };
      });
      const md = cm.replace(/WDRIMG_(\d+)/g, (m, d) => `WDRIMG_${used.indexOf(Number(d))}`);
      const r = el.getBoundingClientRect();
      const top = Math.round(r.top - (scRect ? scRect.top : 0) + base);
      return { key, y: top, top, height: Math.round(r.height), md, imgs };
    };

    if (outerBlocks.length) {
      for (const el of outerBlocks) {
        const b = makeBlock(el, el.getAttribute('data-block-uuid'));
        if (b) blocks.push(b);
      }
    } else {
      for (const child of rootInfo.el.children) {
        const b = makeBlock(child, '');
        if (b) blocks.push(b);
      }
    }
  } catch (e) { /* 某些布局无法测量，忽略 */ }

  const bodyChars = (document.body.innerText || '').replace(/\s+/g, '').length;
  const rootChars = (rootInfo.el.innerText || '').replace(/\s+/g, '').length;
  let maxBlock = rootChars;
  for (const el of document.querySelectorAll('div,section,article,main')) {
    if (el.closest('nav,header,footer,aside')) continue;
    const l = (el.innerText || '').replace(/\s+/g, '').length;
    if (l > maxBlock) maxBlock = l;
  }
  const ratio = maxBlock ? rootChars / maxBlock : 1;

  if (md.length < 40) warnings.push('正文提取不足 40 字，可能未登录、需申请权限，或正文在 canvas 中');
  if (ratio < 0.6 && maxBlock > 400) warnings.push(`正文覆盖率偏低（选中容器仅占最大内容块 ${Math.round(ratio * 100)}% 文字），可能漏内容`);
  if (/扫码登录|请登录后|申请访问权限|无访问权限|权限申请/.test(document.body.innerText || '')) warnings.push('页面出现登录/权限提示，请确认已登录且有阅读权限');
  if (window.top === window.self && document.querySelectorAll('iframe').length && (document.body.innerText || '').length < 800) warnings.push(`页面含 ${document.querySelectorAll('iframe').length} 个 iframe，正文可能在内`);

  const stripInvisible = (s) => String(s || '').replace(/[\u200b-\u200f\u202a-\u202e\u2060-\u206f\u2066-\u2069\u00ad\u061c\ufeff]/g, '').trim();
  let title = stripInvisible((document.title || '').replace(/\s*[·|-]\s*钉钉文档\s*$/, ''));
  if (!title || title === location.hostname) {
    const h1 = rootInfo.el.querySelector('h1, h2');
    if (h1 && (h1.innerText || '').trim().length > 1 && (h1.innerText || '').trim().length < 120) title = stripInvisible(h1.innerText);
  }

  return {
    url: location.href,
    title,
    root: rootInfo.how,
    markdown: md,
    blocks,
    images,
    stats: {
      chars: md.length,
      images: images.length,
      tables: (md.match(/^\|\s*-{3}/gm) || []).length,
      codeBlocks: Math.floor((md.match(/^```/gm) || []).length / 2),
    },
    coverage: { bodyChars, rootChars, maxBlock, ratio: Math.round(ratio * 100) / 100 },
    warnings,
  };
})()