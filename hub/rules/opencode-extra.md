# OpenCode 增量规则（opencode-extra.md）

## 图片识别规范（识图 / UI 走查必读，违反会导致超时或识别不准）

背景：GLM 视觉推理对大 PNG 和长输出很慢，MCP 工具执行超时短且不可配，
所以必须「先把图变小/切片 + 单次任务拆小 + 优先走主模型直接读图」。

### 1. 识别前先做图片预处理（必做）
- 所有图片先转 JPEG、最长边 ≤1600、质量 75，再喂给识别工具：
  `sips -Z 1600 -s format jpeg -s formatOptions 75 原图.png --out /tmp/oc/原图.jpg`
- 输出目录不存在就先 `mkdir -p /tmp/oc`。
- 转换后仍 >400KB 的，说明是超长拼接图，禁止继续硬压缩（会把文字压糊），改走第 2 步切片。

### 2. 长图先切片，禁止整张压小
- 高度 >2500px 的图（TAPD 走查对比图常见）按高度切片，每段高度 ≤2000px：
  ```bash
  python3 - <<'EOF'
  from PIL import Image; import sys
  im = Image.open(sys.argv[1]); w, h = im.size
  n = max(1, round(h / 2000))
  for i in range(n):
      im.crop((0, i*h//n, w, (i+1)*h//n)).save(f"/tmp/oc/{sys.argv[2]}_{i}.jpg", quality=80)
  EOF
  ```
- 没有 PIL 就用 ImageMagick：`magick 原图.png -crop 100%x2000 +repage /tmp/oc/seg_%02d.jpg`。
- 每段单独识别，识别完再汇总；不允许把整张长图缩到文字看不清后一次识别。

### 3. 工具选择与超时策略
- 优先用 `look_at` / `read` 直接把图给主模型识别（快、稳，不走 MCP 执行超时）。
- `zai-mcp-server_analyze_image` 只用于对局部细节做第二轮确认。
- analyze_image 连续超时 2 次：立即放弃、不再重试，直接换 look_at/read 分段识别。

### 4. 一次调用只做一件事
- 拆成多轮：第 1 轮「逐字转录图中所有文字/标注」，第 2 轮「每条标注指向哪个区域」，
  第 3 轮「对比差异给结论」。
- 禁止一次要求「提取 + 分析 + 对比 + 总结」全做完（输出越长越容易超时）。

### 5. 准确性要求
- 图中文字逐字照抄，禁止改写、翻译或"自动纠正"错别字。
- 每条标注给一个可核对的锚点（附近的原文文字或区域描述）。
- 走查类任务最终结果用表格输出：`序号 | 标注原文 | 指向区域 | 问题类型 | 建议`。
- 没看清、有歧义的地方明确标"不确定"，禁止编造图中不存在的标注。
