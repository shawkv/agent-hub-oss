# 站点适配与故障排查

## 已适配选择器

| 站点 | 域名匹配 | 正文选择器（按优先级） |
|---|---|---|
| 钉钉文档 | `dingtalk.com` | `.doc-content` → `[class*="doc-content"]` → `.ProseMirror` |
| 飞书文档 | `feishu.cn` / `larksuite.com` / `larkoffice.com` | `.docx-page-block` → `.page-main-content` → `[data-page-id] .docx-content` |
| Notion | `notion.so` / `notion.site` | `.notion-page-content` → `.notion-scroller` |
| 语雀 | `yuque.com` | `.lake-content` → `.ne-viewer-body` |
| 腾讯文档 | `docs.qq.com` | `.ql-editor` → `.docs-editor-container` |
| Google Docs | `google.com` | `#docs-editor-container` → `.kix-page` |
| Confluence | `atlassian.net` | `#main-content` → `.ak-renderer-document` |
| 石墨 / WPS / 金山 | `shimo.im` / `wps.cn` / `kdocs.cn` | `.doc-content` → `.editor-content` → `.ql-editor` |
| 微信公众号 | `mp.weixin.qq.com` | `#js_content` → `.rich_media_content` |
| 通用技术博客 | csdn / juejin / cnblogs / 简书 / 阮一峰 / 菜鸟 | `#content_views` / `.article-content` / `.markdown-body` 等 |

未命中时按通用启发式：`article` → `[role=main]` → `main` → `.markdown-body` → `.ProseMirror` → `#content` → 按「文字长度 − 2×链接文字 − 导航区惩罚」打分取最高。

**新增站点**：在 `scripts/extract-inline.js` 的 `SITE_RULES` 顶部加一条 `{ re, sel: [...] }`，然后重跑一篇该站文档验证。

## 平台特殊行为

### 钉钉文档
- 新版走**仓颉编辑器**：正文在 iframe（`/note/preview`）内的 `[data-cangjie-content]`，每个段落带稳定的 `data-block-uuid`
- 采用**虚拟滚动**：只有视口附近的块挂到 DOM，必须边滚边抓；脚本按 UUID 合并、按滚动区间校验覆盖
- 标题是 `<h1>/<h2>`，层级可直接保留；图片在块内，按块局部索引绑定
- 需要**同企业账号**登录；跨企业只看到「申请权限」
- 折叠块（toggle）不展开就不渲染，脚本不会自动点开；需要在页面上手工展开后再抓
- 内嵌附件是卡片，不是 `<img>`，抓不到文件本体
- 水印是独立浮层，脚本按 class 含 `watermark` 跳过
- 同一文档多次抓取应得到完全一致的 Markdown（可用 `shasum` 校验）

### 飞书 / Lark
- 公开分享页（`?from=...`）通常可直接读；企业内文档需登录
- 部分文档正文在 iframe 内，脚本的 frame 选择会处理

### Notion
- 公开页可读；表格/数据库转成 Markdown 表格时合并单元格会丢
- 代码块、callout 保留为普通段落/引用

### Google Docs
- 正文在 canvas + 绝对定位 span 里，`innerText` 常常为空或乱序 → 脚本会告警
- 可行替代：文档内「文件 → 下载 → Markdown/Word」，或用无障碍模式（`?` 参数）再抓

### 在线 PDF
- Chrome 内置 PDF 阅读器不在 DOM 里渲染文字，脚本检测 `.pdf` 后直接提示
- 改用 pdf skill：先下载，再按页渲染阅读

## 故障矩阵

| 症状 | 定位 | 处理 |
|---|---|---|
| `正文提取不足 40 字` | 登录墙 / 权限 / canvas | 有界面模式加 `--wait-login 180` |
| 只抓到导航 | 根节点选错 | 检查 `meta.json` 的 `root` 字段，加站点选择器 |
| 图片数量对不上 | 懒加载未触发 | `--max-scroll 100`；确认滚动到底 |
| 图片文件很小/空白 | 1x1 占位图或截断 | 看 `meta.json` 里 `images[].src` 是否为真实 CDN 地址 |
| 图片 403 | 签名过期、缺 referer | 脚本已带 referer 并回退元素截图 |
| 表格错行 | colspan/rowspan | 已做占位填充，复杂合并表建议人工核对 |
| 文字重复两遍 | 移动端/桌面端双 DOM | 隐藏节点会被跳过；仍重复则加更精确的根选择器 |
| 页面无限滚动 | 信息流 | `--max-scroll` 限制次数，避免拉取过多 |

## 校验报告

每次抓取输出四项：正文覆盖率、图片完整、图片去重、正文非空。`✓` 通过、`!` 留意、`✗` 失败。

- **覆盖率** = 选中容器字数 / 页面最大内容块字数。低于 50% 记 `✗`，说明根节点选错或漏块
- **图片完整** = 保存数 + 跳过的小图标数 是否等于页面图片数；坏图（文件头解析失败）单独计数
- 详细数据在 `meta.json`：`coverage`、`checks`、`images[]`（含类型/尺寸/字节数）、`elapsedMs`

## 调试技巧

```bash
# 看选中的根节点和统计
cat /tmp/web-doc-reader/<dir>/meta.json

# 只验证结构，不下载图
node scripts/read-doc.mjs "<url>" --headless --no-images --out /tmp/probe
```

若页面需要登录但持久化 profile 里没有登录态，用 `--cdp` 接管你日常 Chrome：

```bash
# macOS：用独立 profile 启动调试端口（Chrome 136+ 默认 profile 会忽略该参数）
open -na "Google Chrome" --args --remote-debugging-port=9222 \
  --user-data-dir="$HOME/.web-doc-reader/cdp-profile"
node scripts/read-doc.mjs "<url>" --cdp http://127.0.0.1:9222
```