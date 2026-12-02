---
name: literature-structured-notes
description: >
  把真实科研论文整理成"章节对齐 + 字段化论文卡片 + 可检索知识点 + 可机器复核的来源锚点"
  的结构化笔记，每条关键结论回链原文章节/段落/页码/图表，无法判断的内容如实标注而不猜测。
  用于"文献总结与结构化笔记 / 阅读并回答问题同时给出依据"类任务：给定论文材料与阅读要求时触发；
  纯翻译、润色、画图、写稿或输入不是科研文献时不触发。
---

# 文献总结与结构化笔记（Reading · 阅读10）

目标四词：**对得上**（骨架按论文自身章节/论证顺序）、**留得住**（研究问题、数据、方法条件、发现、局限都记，含前提条件）、**找得回**（每条关键笔记回链可机器复核的锚点）、**用得上**（字段化卡片 + 可检索知识点）。

## 1. 触发与不触发
- **触发**：任务要求"总结/笔记/结构化/回答问题并给依据"，且输入含真实科研论文（PDF/MD/TXT/JSON/JATS XML）。
- **不触发**：纯翻译、润色、画图、写稿；输入不是科研文献；或只要求一句话观点。

## 2. 输入契约（运行时在 `/input/`）
- `/input/case.json`：`case_id`、`output_contract`（必须逐字段覆盖）、任务说明与材料路径。
- `/input/task.md`：题目要求与评分口径。
- 实际论文材料以 `/input/` 下真实文件为准，**不依据文件名/标签假设内容**。

## 3. 工作流（短命令树：探明 → 切分 → 直写终稿 → 两级审计 → 契约校验）
1. **探明输入**（自适应探测真实文件名与结构）：
   ```bash
   python /skills/weekly-skill/scripts/harbor_case.py inspect --case /input/case.json --input-dir /input
   ```
   记住 `case_id`、`output_contract` 全部字段名、材料真实路径。据此决定是否需要先抽 PDF 文本（见第 5 步，文本材料跳过抽取）。

2. **确定性切分锚点层**（机器步骤，输入自适应，不要跳过）：
   ```bash
   python /skills/weekly-skill/scripts/notes_engine.py outline --input-dir /input --out /app/work/outline.json --out-md /app/work/outline.md
   ```
   `outline` 自动读 MD/TXT/JSON/JATS XML/PDF，为每段生成 `section_id`、`para_id`、精确 Unicode 字符区间 `[char_start, char_end)`（左闭右开，以规范化全文为基准）与 12 位 `sha256` 前缀。这些是后续笔记引用/审计的唯一锚点层，可独立复核。

3. **直接落盘终稿（取消强制中间 JSON 搬运）**：DeepSeek 直接按 `case.json` 撰写并写入
   - `/app/output/result.json`：主结果，逐字段覆盖 `output_contract`；
   - `/app/output/structured_notes.md`：可编辑/可阅读的结构化笔记（章节笔记 + 论文卡片 + 知识点清单 + 来源锚点）。
   每条笔记标 `provenance_role: author_work | cited_prior_work | inferred`、`preconditions`（让结论成立的前提），未报告项写 `not_reported`；锚点优先用 `para_id`/`section_id`/`char_start`/`char_end`/`sha256`，页锚可并存（`p3`）。若仅需要临时工作草稿，可写到 `/app/work/`，但终稿只写 `/app/output/`。

4. **两级审计（只报不删）**：
   ```bash
   python /skills/weekly-skill/scripts/notes_engine.py audit-notes --result /app/output/result.json --outline /app/work/outline.json --contract /input/case.json --out /app/work/audit_report.json
   ```
   - 直接适配 `result.json` 或 `.md` 的任意字段命名（递归扫描带锚点/文本键的对象）；
   - 按 `output_contract`（或 `--requested-fields`）动态裁剪检查范围；
   - `HARD_ERROR`（rc=1）仅限：真实不存在锚点（`para_id`/`section_id`/`sha256`/页/字符区间越界）、编造引文（verbatim `quote`/`citation` 词重叠 <35%）、契约字段缺失或 `case_id` 错；
   - 疑似数字位序颠倒（`41` vs `14`）与跨节数值矛盾报 `CRITICAL_REVIEW`（rc=0，高可见提示，**不误杀合理改写**）；
   - 改写/弱接地只报 `ADVISORY_WARN`。审计只读，绝不删除终稿。

5. **契约兜底（递归校验）**：
   ```bash
   python /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json
   ```
   校验 `case_id` 值+类型 100% 一致、`output_contract` 全部字段齐备（递归）、`sources`/`uncertainty`/`change_records` 存在、`status` 合法。

## 4. 输出契约
`result.json` 最小 schema（其余字段按 `output_contract` 逐字段填）：
```json
{
  "case_id": "<与 /input/case.json 完全一致（值+类型）>",
  "status": "completed|partial|unverifiable|refused",
  "status_detail": "<非 completed 时说明原因与人工接管位置>",
  "<output_contract 字段...>": "<逐字段填充>",
  "section_notes": [
    {"section_id": "sec-3", "heading": "Results", "para_ids": ["sec-3-para001"],
     "purpose": "...", "methods": "...", "results": "...", "takeaway": "...",
     "locator": "p3", "preconditions": ["..."], "provenance_role": "author_work"}
  ],
  "paper_card": {"research_question": "...", "data": "...", "method_conditions": "...",
                 "main_findings": "...", "limitations": "...", "not_reported": ["..."],
                 "comparability_note": "...", "provenance_role": "author_work"},
  "knowledge_points": [
    {"id": "kp-001", "type": "concept|variable|method|conclusion", "term": "...",
     "aliases": [], "definition": "...", "locator": "p3", "para_id": "sec-3-para001",
     "quote": "<原文逐字短引>", "confidence": "reported|inferred|unknown",
     "preconditions": [], "provenance_role": "author_work"}
  ],
  "sources": [{"locator": "p3 / sec-3-para001", "quote": "<原文短引>", "kind": "evidence|method|note"}],
  "uncertainty": [{"item": "...", "reason": "...", "handling": "not_reported|indeterminate|ambiguous|[CITATION_NEEDED]"}],
  "change_records": [{"action": "...", "reason": "..."}],
  "artifacts": ["structured_notes.md"]
}
```
`structured_notes.md` 用同一字段内容写成 Markdown（章节笔记按原文章节顺序 + 论文卡片 + 知识点清单 + 来源锚点），便于人读与复用。>10 条知识卡片时才可选跑 `dedup-knowledge`（只出报告不改稿）：
```bash
python /skills/weekly-skill/scripts/notes_engine.py dedup-knowledge --result /app/output/result.json --out /app/work/dedup_report.json
```

## 5. 诚实边界与反幻觉
- 材料缺失/扫描无文字层/加密 → `status=refused` 或 `partial`，写 `status_detail`，交人工；不编造文本。
- 未报告/无法判断用统一标记：`not_reported`、`[MISSING: author_confirm]`、`[CITATION_NEEDED]`、`[UNREADABLE]`、`indeterminate`、`ambiguous`。
- 三档置信：`reported`（原文报告）/ `inferred`（原文推断，写依据）/ `unknown`（未报告或无法判断）；不把推断写成事实。
- 逐字保真：数字、单位、变量、上下标、希腊字母、公式、引用编号不"顺手修正"。
- 同义术语并入 `aliases`，矛盾结论都保留并进 `uncertainty`。

## 6. 失败与边界
- PDF 无法打开/加密 → 记录并 `status=refused`；无文字层 → `status=partial` 并记录需 OCR 页（平台提供 OCR 时先 OCR 再走同一流程）。
- 标题检测失败/双栏错序 → 以人工阅读校正，检测产物仅作候选；差异写进 `change_records`。
- 锚点被 `audit-notes` 判 `HARD_ERROR` → 修正定位或降级为 `inferred`/`unknown`，不得删除正确内容去迎合审计。
- 超预算 → 先落已完成的部分 `result.json`（`status=partial`），增量完善。

## 7. 资源清单
- `scripts/notes_engine.py`：`outline`（自适应切分锚点）/ `audit-notes`（两级审计）/ `dedup-knowledge`（保条件去重报告）。
- `scripts/verify_contract.py`：递归契约校验（case_id + output_contract + 诚实字段）。
- `scripts/harbor_case.py`：兜底工具 `inspect`/`scaffold`/`extract-pdf`/`validate`。
- `resources/field_dict.md`：字段字典与机器/人工核验边界。
- `resources/notes_template.md`：无标题检出时的回退笔记模板（示例）。
- `resources/example_card.json`：论文卡片示意（示例，非正式答案）。
- `README.md`：架构、依赖、安装/运行、局限、维护信息。
- `examples/minimal_example.md`：合成示意 EXAMPLE（不冒充正式结果）。
