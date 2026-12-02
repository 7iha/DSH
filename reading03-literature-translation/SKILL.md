---
name: literature-translation
description: >
  把科研文献按"术语稳、段落全、关系准、可核验"四条口径翻译成可复核的双语对照结果：
  单命令切段+6类占位符保护+抽取锁定术语表，按节批量直译直接写 /app/output/result.json 与
  bilingual_translation.md，再用两级严重度直审终稿（HARD_ERROR 阻塞 / REVIEW_WARN 提示）。
  用于"文献翻译"类任务（给定科研文献与翻译要求时触发）；纯问答、纯解析、润色改写或
  输入不是文献时不用。
---

# 文献翻译（Reading · 文献翻译）

## 1. 触发与目标
触发：任务要求把真实科研文献翻译成可复核双语对照结果（含术语表、段落级对照、译文核验）。
四件事：**术语稳**（术语表真正执行）、**段落全**（段号与原文一一对应）、**关系准**（数字/单位/公式/引用/否定/限定保真）、**可核验**（每段指回原文）。

## 2. 命令树（短、低摩擦）
第一步永远探明输入，然后单命令预处理，再直译写终稿，最后两级直审。
```bash
python /skills/weekly-skill/scripts/harbor_case.py inspect --case /input/case.json --input-dir /input
python /skills/weekly-skill/scripts/translation_pipeline.py segment --input-dir /input --out /app/work/segments.json --out-glossary /app/work/glossary.json --out-md /app/work/source_masked.md
# …逐节直译（见第 3 节）：直接写 /app/output/result.json …
python /skills/weekly-skill/scripts/translation_pipeline.py render --target /app/output/result.json --out /app/output/bilingual_translation.md
python /skills/weekly-skill/scripts/translation_pipeline.py verify --target /app/output/result.json --segments /app/work/segments.json --glossary /app/work/glossary.json
python /skills/weekly-skill/scripts/verify_contract.py --result /app/output/result.json --case /input/case.json
```
> `segment` 通吃 MD/TXT/JSON/JATS XML/PDF，自动探测 `/input/` 下真实材料文件，绝不硬编码文件名。

## 3. 逐节直译（携带锁定术语表）
1. 读 `/app/work/glossary.json`：给所有 `target` 为空的术语填唯一锁定译名；`verbatim:true`（化学式）保持原文，不得改。
2. 读 `/app/work/source_masked.md`，按 `para_id` 顺序逐节翻译（标题/摘要/正文/图注/结论/参考文献都要覆盖）。**每个 `[[KIND_n]]` 占位符逐字复制进译文，不得改写、删减、重编号**；带单位的量（如 `2.35 eV`、`25 °C`）数值与单位按原文保留，不"顺手换算"。
3. 直接写 `/app/output/result.json`（schema 见第 5 节）：`bilingual_translation.paragraphs[]` 每段含 `para_id/page/section/source/translation/status`。长文超预算时先落已完成段落，`status=partial`。
4. `render` 把占位符还原成原文，生成可读的 `bilingual_translation.md`；`verify` 直审终稿。

## 4. 两级严重度（verify）
- **HARD_ERROR（rc=1，阻塞，必须修）**：段号缺失/多余/重复；占位符丢失或泄漏；量级错误（`5 mg → 50 mg`、`25 °C → 25 K`）；`status` 非法。
- **REVIEW_WARN（rc=0，只提示不阻塞）**：等价单位改写（`5 mg → 0.005 g`）、同段跨组数值调换/重排、锁定译名缺失、原文术语残留、否定/限定漂移。逐条要么回填，要么写进 `uncertainty` 说明人工确认。
- `--strict`：0=全过 / 1=仅 WARN / 2=有 HARD_ERROR。

## 5. result.json schema（必含，且逐字段覆盖 output_contract）
```json
{
  "case_id": "<与 /input/case.json 值+类型完全一致>",
  "status": "completed|partial|unverifiable|refused",
  "status_detail": "<非 completed 时说明原因与可接管位置>",
  "<output_contract 字段…>": "<按题要求填充>",
  "bilingual_translation": {
    "file": "bilingual_translation.md",
    "paragraphs": [
      {"para_id": "p001", "page": 2, "section": "abstract",
       "source": "原文（未掩码）", "translation": "译文（保留占位符）",
       "status": "translated|untranslated", "notes": ""}
    ]
  },
  "glossary": {"file": "glossary.md", "terms": [{"source": "perovskite", "target": "钙钛矿", "verbatim": false, "scope": "all", "basis": "首次出现于摘要"}]},
  "verification_checklist": {"numbers_units": [], "formulas_refs": [], "citations": [], "negation_hedge": [], "human_review": []},
  "sources": [{"locator": "p.2 / para p004", "quote": "原文短引", "kind": "evidence"}],
  "uncertainty": [{"item": "…", "reason": "…", "handling": "…"}],
  "change_records": [{"action": "…", "reason": "…"}],
  "artifacts": ["bilingual_translation.md", "glossary.md", "verification_checklist.md"]
}
```
诚实标记统一使用：`[MISSING: author_confirm]`、`not_reported`、`[CITATION_NEEDED]`、`[UNREADABLE]`、`indeterminate`、`ambiguous`。译不准处进 `uncertainty`，不写成事实。

## 6. 失败与边界
- 材料无法打开/加密 → `status=refused`；扫描件无文字层/公式图表为图片 → `status=partial`，读不出的位置标注 `[UNREADABLE]`，不猜。
- 术语歧义 → 在 glossary `basis` 记录并列入人工确认；不得擅自换译名。
- 超预算 → 先保存已完成段落与部分 result.json（`status=partial`），`change_records` 记录增量。

## 7. 最小调用示例（示意，非正式答案）
```bash
python /skills/weekly-skill/scripts/harbor_case.py inspect --case /input/case.json --input-dir /input
python /skills/weekly-skill/scripts/translation_pipeline.py segment --input-dir /input --out /app/work/segments.json --out-glossary /app/work/glossary.json --out-md /app/work/source_masked.md
# …填术语表、逐节翻译、写 /app/output/result.json …
python /skills/weekly-skill/scripts/translation_pipeline.py render --target /app/output/result.json --out /app/output/bilingual_translation.md
python /skills/weekly-skill/scripts/translation_pipeline.py verify --target /app/output/result.json --segments /app/work/segments.json --glossary /app/work/glossary.json
python /skills/weekly-skill/scripts/verify_contract.py --result /app/output/result.json --case /input/case.json
```
