---
name: literature-pdf-parsing
description: >
  把科研 PDF 解析成可复核的结构化结果：
  阅读顺序、章节/段落 IR、表格、公式、题注、参考文献、脚注与 OCR，
  均保留页码、bbox、line id 和不确定性；读不出的部分不猜补。
  用于“文献文档解析”及要求原文证据的提取/问答；
  纯翻译、润色或观点总结不触发。
---

# 文献 PDF 结构化解析（V5）

## 1. 目标与边界
- 四件事：**提得全、排得对、拆得清、核得回**。
- 原始行是事实，推断只作候选。
- 输入为 `/input/case.json`、`task.md` 与真实 PDF。
- 先看 `output_contract`，不按文件名猜内容。
- 输出留在 `/app/output`；临时渲染/OCR 图片放 `/app/work`。

## 2. 低摩擦执行顺序
1. **第一条命令先落可交付骨架，防超时零交付**：
   ```bash
   python /skills/weekly-skill/scripts/harbor_case.py scaffold /app/output --case /input/case.json
   ```
2. 探明字段与材料，再 probe 路由：
   ```bash
   python /skills/weekly-skill/scripts/harbor_case.py inspect --case /input/case.json --input-dir /input
   python /skills/weekly-skill/scripts/pdf_parser_toolkit.py probe --input-dir /input --out /app/work/probe.json
   ```
   `refused_*` → 按真实原因把骨架改为 `status=refused`。
   `ocr_required` → parse 加 `--ocr-pages auto`。
3. **parse 一次生成事实源与终稿工件**：
   ```bash
   python /skills/weekly-skill/scripts/pdf_parser_toolkit.py parse "<真实PDF路径>" --out /app/output/parsed_document.json --report /app/output/layout_quality_report.md --full-text /app/output/full_text.md
   ```
   自动生成 `tables.md`、`tables.html`。
   不要时可加 `--no-table-exports`。
   扫描页用 `--ocr-pages auto`。
   中文 OCR 明确加 `--ocr-lang chi_sim+eng`（默认 `eng`）。
4. 低覆盖、跨页表或公式页可视觉复核：
   ```bash
   python /skills/weekly-skill/scripts/pdf_parser_toolkit.py render "<真实PDF路径>" --out-dir /app/work/renders --pages auto
   ```
5. **直接按 contract 写 `/app/output/result.json`**。
   不制作手工大中间 JSON。
6. 终检：
   ```bash
   python /skills/weekly-skill/scripts/validate_output.py /app/output/result.json --case /input/case.json --structure
   python /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json
   ```

## 3. document IR → output_contract 填法
- IR 含 `sections[]`、`paragraphs[]`、`captions[]`、`footnotes[]`。
- 另有 `references[]`、`front_matter_candidates[]`、`uncertainties[]`。
- 章节取 `section_id/level/number/title/page/bbox/line_ids`。
- 层级与续接是带 confidence 的启发式候选。
- 正文取 `paragraphs[]`；`raw_lines` 才是一行一证的原文。
- `text` 仅是原始行以 LF 明确 join。
- 跨页段保持两个 `para_id`，用 `continued_from/continues_on` 链接。
- 不得静默合并或恢复行末连字符。
- 参考文献取 `references[]`。
- `uncertain=true` 表示未观察到编号拆分，保留原段，不编造边界。
- 表格取 `pages[].tables[]` 与两个表格导出；逐格复制，不合并、不改字。
- 公式取 `formula_candidates[]`，题注/脚注取同名 IR 数组。
- 用 `line`/`line_ids` 回查原行。
- `front_matter_candidates` 不是已验证元数据；语义不明时标候选。
- 问题型字段可摘取短引。
- 每个关键结论配 `sources[].locator`（`pN`）与原文 `quote`。
- 需要时加 `line_id(s)`。
- 页眉页脚仅在原行 `chrome` 中分类，不进入正文 IR。
- 覆盖率/OCR/续接异常写入 `uncertainty`。

## 4. result.json 最低形状
```json
{
  "case_id": "<与 case.json 值及类型一致>",
  "status": "completed|partial|unverifiable|refused",
  "status_detail": "<非 completed 时写真实限制>",
  "<output_contract全部字段>": "<从 document IR 与 pages 表格/公式填充>",
  "sources": [
    {"locator": "p1", "line_id": "p1-l0_0", "quote": "原文短引"}
  ],
  "uncertainty": [
    {"item": "…", "reason": "…", "handling": "…"}
  ],
  "change_records": [
    {"action": "parse_and_fill", "reason": "traceable extraction"}
  ],
  "artifacts": [
    "parsed_document.json",
    "full_text.md",
    "tables.md",
    "tables.html",
    "layout_quality_report.md"
  ]
}
```

## 5. 审计与硬红线
- `HARD_ERROR` 只用于客观契约错误、占位符、不存在页/line id 等，rc=1。
- quote 不完全匹配是 `CRITICAL_REVIEW`，默认 rc=0。
- 合理简写交复核，不误删内容。
- 缺工具、加密、乱码、扫描失败均诚实降级。
- 使用 `not_reported`、`indeterminate`、`[UNREADABLE]` 等边界标记。
- 禁止依据常识补字、修正公式/单元格、伪造 OCR 或把推断写成确定语义。
- `full_text.md` 按最终 IR 和页界输出。
- 表格/公式只在其锚点出现一次，line id 可核回。
- 自检：`python /skills/weekly-skill/scripts/pdf_parser_toolkit.py selftest`。
- 细节与文本生成规则见 `README.md`。
- 最小合成调用见 `examples/minimal_example.md`。
