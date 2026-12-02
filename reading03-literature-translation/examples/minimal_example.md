# 最小调用示例（合成示意 EXAMPLE，非正式答案）

> 本示例使用自造合成输入演示接口与完整流程，**不冒充任何正式案例结果**。

## 1. 合成输入 `/input/`
`/input/case.json`：
```json
{
  "case_id": "EXAMPLE-CASE-000",
  "output_contract": {
    "bilingual_table": "段落级双语对照表",
    "glossary": "术语表"
  },
  "task": "把材料翻译为可复核的双语对照结果"
}
```
`/input/paper.md`（合成示意文献片段）：
```markdown
# Perovskite Solar Cells

## Abstract
The bandgap decreased from 2.35 eV to 1.98 eV after adding 5 mg of CsPbBr3.
The efficiency reached 12.4% for Group A and 8.1% for Group B [12].

## Conclusion
These results suggest that the method may improve stability.
```

## 2. 调用流程
```bash
# 1) 探明输入
python /skills/weekly-skill/scripts/harbor_case.py inspect --case /input/case.json --input-dir /input
# 2) 单命令预处理：切段 + 占位符 + 初始锁定术语表
python /skills/weekly-skill/scripts/translation_pipeline.py segment --input-dir /input \
  --out /app/work/segments.json --out-glossary /app/work/glossary.json --out-md /app/work/source_masked.md
# 3) 逐节直译（此处由 Agent 完成）并直接写 /app/output/result.json
# 4) 生成可读双语对照
python /skills/weekly-skill/scripts/translation_pipeline.py render --target /app/output/result.json --out /app/output/bilingual_translation.md
# 5) 两级直审
python /skills/weekly-skill/scripts/translation_pipeline.py verify --target /app/output/result.json --segments /app/work/segments.json --glossary /app/work/glossary.json
# 6) 契约兜底
python /skills/weekly-skill/scripts/verify_contract.py --result /app/output/result.json --case /input/case.json
```

## 3. 示意 `/app/output/result.json`（片段）
```json
{
  "case_id": "EXAMPLE-CASE-000",
  "status": "completed",
  "bilingual_table": "段落级双语对照表（见 artifacts/bilingual_translation.md）",
  "glossary": "术语表（见 artifacts/glossary.md）",
  "bilingual_translation": {
    "file": "bilingual_translation.md",
    "paragraphs": [
      {"para_id": "p001", "page": null, "section": "title",
       "source": "Perovskite Solar Cells", "translation": "钙钛矿太阳能电池",
       "status": "translated"},
      {"para_id": "p002", "page": null, "section": "abstract",
       "source": "The bandgap decreased from 2.35 eV to 1.98 eV after adding 5 mg of CsPbBr3.",
       "translation": "加入 5 mg CsPbBr3 后，带隙从 2.35 eV 降低到 1.98 eV。",
       "status": "translated"}
    ]
  },
  "glossary": {"terms": [
    {"source": "CsPbBr3", "target": "CsPbBr3", "verbatim": true, "scope": "all", "basis": "chemical formula kept verbatim"},
    {"source": "perovskite", "target": "钙钛矿", "verbatim": false, "scope": "all", "basis": "首次出现于标题"}
  ]},
  "sources": [{"locator": "para p002", "quote": "2.35 eV to 1.98 eV", "kind": "evidence"}],
  "uncertainty": [],
  "change_records": [{"action": "fill", "reason": "example only"}],
  "artifacts": ["bilingual_translation.md", "glossary.md", "verification_checklist.md"]
}
```

## 4. 示意 `verify` 输出（两级严重度）
```
{"paragraphs_source": 3, "paragraphs_target": 3, "hard_errors": 0, "review_warns": 1, "glossary_terms": 2}
REVIEW_WARN: p002 equivalent_unit_reformatted: 5 mg -> 0.005 g (equivalent after SI conversion; confirm intent)
```
`equivalent_unit_reformatted` 是 rc=0 的提示项；若出现 `5 mg -> 50 mg` 则报
`HARD_ERROR: quantity_missing_or_changed` 并以 rc=1 阻塞。
