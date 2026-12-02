# 最小调用示例（**合成示意 EXAMPLE，不冒充正式案例结果**）

> 以下输入与输出均为虚构的合成材料，仅用于说明接口与完整使用流程；不是任何正式测试案例
> 的答案，也不代表平台评分结果。

## 1. 合成输入

`/input/case.json`（示意）：

```json
{
  "case_id": "EXAMPLE-CASE-000",
  "task": "把材料整理成结构化笔记并给出可复核依据（示意）",
  "output_contract": {
    "section_notes": {"type": "array", "description": "按原文章节顺序的章节笔记"},
    "paper_card": {"type": "object", "description": "字段化论文卡片"},
    "knowledge_points": {"type": "array", "description": "可检索知识点"}
  },
  "material": "/input/example_paper.txt"
}
```

`/input/example_paper.txt`（合成示意，非真实论文）：

```text
Abstract
We tested whether variable X improves outcome Y. The main effect was 41% in Group A.

Introduction
Prior work reported 14% improvement using method B. This study extends that work.

Methods
n=120 synthetic samples; two groups; measured Y after treatment.

Results
Group A improved 41% versus baseline. Group B improved 14% versus baseline.

Conclusion
X improves Y under the condition that the dose is held fixed; long-term effect not reported.
```

## 2. 调用步骤

```bash
# 1) 探明输入
python /skills/weekly-skill/scripts/harbor_case.py inspect --case /input/case.json --input-dir /input

# 2) 确定性切分锚点层
python /skills/weekly-skill/scripts/notes_engine.py outline --input-dir /input --out /app/work/outline.json --out-md /app/work/outline.md

# 3) DeepSeek 直写终稿（此处给出示意终稿片段，见第 3 节）

# 4) 两级审计
python /skills/weekly-skill/scripts/notes_engine.py audit-notes --result /app/output/result.json --outline /app/work/outline.json --contract /input/case.json --out /app/work/audit_report.json

# 5) 递归契约校验
python /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json
```

## 3. 示意输出片段（EXAMPLE）

`/app/output/result.json`（示意，字段以实际 `output_contract` 为准）：

```json
{
  "case_id": "EXAMPLE-CASE-000",
  "status": "completed",
  "section_notes": [
    {"section_id": "results", "heading": "Results", "para_ids": ["results-para001"],
     "purpose": "报告两组改善幅度（示意）", "results": "Group A 41%, Group B 14%（示意）",
     "locator": "p1", "preconditions": ["剂量固定（示意）"], "provenance_role": "author_work"}
  ],
  "paper_card": {
    "research_question": "X 是否改善 Y（示意）", "data": "n=120 合成样本（示意）",
    "method_conditions": "两组、处理后测 Y（示意）",
    "main_findings": "A 组 41%、B 组 14%（示意）",
    "limitations": "长程效果未报告（示意）",
    "not_reported": ["长程效果"],
    "comparability_note": "可按样本量与改善幅度比较（示意）",
    "provenance_role": "author_work"
  },
  "knowledge_points": [
    {"id": "kp-001", "type": "conclusion", "term": "X improves Y（示意）",
     "definition": "X 在剂量固定下改善 Y（示意）", "locator": "p1",
     "quote": "X improves Y under the condition that the dose is held fixed（示意）",
     "confidence": "reported", "preconditions": ["剂量固定（示意）"],
     "provenance_role": "author_work"}
  ],
  "sources": [
    {"locator": "p1 / results-para001", "quote": "Group A improved 41% versus baseline（示意）",
     "kind": "evidence"}
  ],
  "uncertainty": [{"item": "长程效果", "reason": "原文未报告", "handling": "not_reported"}],
  "change_records": [{"action": "write", "reason": "EXAMPLE only"}],
  "artifacts": ["structured_notes.md"]
}
```

`/app/output/structured_notes.md`（示意片段）：

```markdown
# 论文结构化笔记（EXAMPLE）
## 论文卡片
| 字段 | 内容 | 锚点 | provenance_role |
|-|-|-|-|
| main_findings | A 组 41%、B 组 14%（示意） | results-para001 | author_work |
## 章节笔记
### Results（results，p1）
- 主要结果：Group A 41%, Group B 14%（示意）
- 前提条件：剂量固定（示意）
## 知识点清单
- kp-001 [conclusion] X improves Y（示意）— 锚点 results-para001
```

## 4. 期望的审计行为（示意）

- 若把 `41%` 误写成 `14%`（跨节数值矛盾 / 疑似位序颠倒）→ `CRITICAL_REVIEW`（rc=0，提示复核）。
- 若给出不存在的 `para_id` 或 `quote` 与原文词重叠 <35% → `HARD_ERROR`（rc=1，需修正或降级）。
- 若 `output_contract` 字段缺失 → `HARD_ERROR`（rc=1）。
