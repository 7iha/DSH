# 最小调用示例（合成示意 EXAMPLE，非正式结果）

> 本文件内容全部为**合成示意**，仅用于说明接口与完整流程，**不冒充任何正式案例结果**。

## 输入（示意）

- `/input/case.json`：`case_id = "EXAMPLE-CASE-000"`，`output_contract = {"nanopublications": ["<assertion list>"]}`
- `/input/paper.pdf` → 抽取后 `/app/work/source.txt`（示意片段）：
  ```
  <<<PAGE 3>>>
  Inhibitor X significantly inhibited tumor growth in A549 cells (p<0.05).
  alpha-synuclein levels decreased after treatment.
  ```

## 命令

```bash
python /skills/weekly-skill/scripts/nanopub_toolkit.py probe --input-dir /input --case /input/case.json
python /skills/weekly-skill/scripts/harbor_case.py extract-pdf /input/paper.pdf --out /app/work/source.txt
python /skills/weekly-skill/scripts/nano_split.py /app/work/source.txt --out /app/work/units.json
# …DeepSeek 直接写 /app/output/result.json（见下）…
python /skills/weekly-skill/scripts/nano_check.py /app/output/result.json --source /app/work/source.txt --vocab /skills/weekly-skill/resources/relation_vocab.json --out /app/work/qa_report.json
python /skills/weekly-skill/scripts/nanopub_toolkit.py export --result /app/output/result.json --source /app/work/source.txt --out-dir /app/output
python /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json
```

## 示意 result.json

```json
{
  "case_id": "EXAMPLE-CASE-000",
  "status": "partial",
  "status_detail": "合成示例，非正式结果",
  "nanopublications": [
    {"id": "a1", "source_id": "s1", "subject": "Inhibitor X", "predicate": "inhibits",
     "object": "tumor growth", "relation": "inhibits", "conditions": "in A549 cells (p<0.05)",
     "evidence_type": "direct_evidence",
     "evidence": {"quote": "Inhibitor X significantly inhibited tumor growth in A549 cells",
                  "locator": "p3 / para2 / sent1", "kind": "direct"},
     "status": "reported", "confidence_basis": ["原文直接陈述", "p<0.05"]},
    {"id": "a2", "source_id": "s1", "subject": "alpha-synuclein", "predicate": "decreases",
     "object": "levels", "relation": "decreases", "conditions": "after treatment",
     "evidence_type": "direct_evidence",
     "evidence": {"quote": "alpha-synuclein levels decreased after treatment",
                  "locator": "p3 / para2 / sent2", "kind": "direct"},
     "status": "reported", "confidence_basis": ["原文直接陈述"]}
  ],
  "sources": [{"id": "s1", "title": "Example Study", "authors": ["Alice Author"], "year": 2023,
               "identifiers": {"doi": "10.1234/example.2023"}, "material_path": "/input/paper.pdf"}],
  "uncertainty": [],
  "change_records": [{"action": "fill", "reason": "EXAMPLE only"}]
}
```

## 示意导出（节选）

`/app/output/nanopub.trig`：

```turtle
@prefix np: <http://www.nanopub.org/nschema#> .
@prefix prov: <http://www.w3.org/ns/prov#> .
@prefix pav: <http://purl.org/pav/> .
@prefix dct: <http://purl.org/dc/terms/> .
@prefix : <http://example.org/nanopub/EXAMPLE_NANOPUB/> .

:Head {
  : np:Nanopublication .
  : np:hasAssertion :assertion .
  : np:hasProvenance :provenance .
  : np:hasPublicationInfo :pubinfo .
}
:assertion {
  <http://example.org/nanopub/EXAMPLE_NANOPUB/entity/Inhibitor_X> <http://purl.obolibrary.org/obo/RO_0002212> <http://example.org/nanopub/EXAMPLE_NANOPUB/entity/tumor_growth> .
}
:provenance {
  :assertion prov:wasDerivedFrom :paper .
  :paper dct:source <https://doi.org/10.1234/example.2023> .
  :paper schema:author "Alice Author" .
}
:pubinfo {
  : pav:createdBy "Nanopub extraction agent" .
}
```

`/app/output/nanopub.jsonld`：JSON-LD 1.1（`@context` + `@graph`，四命名图节点）。
`/app/output/rejected_claims.json`：未通过接地的单条断言自动隔离（含 reason/overlap）。
