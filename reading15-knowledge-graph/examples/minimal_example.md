# 最小调用示例（合成示意 EXAMPLE，非正式案例结果）

> ⚠️ 本文件全部内容为**人工构造的合成示例**，仅用于演示接口与完整使用流程，**不冒充**任何正式测评案例的答案或图谱结果。

## 1. 构造输入（示例，/input/ 内）

```text
/input/case.json                 # case_id + output_contract
/input/corpus-manifest.json      # 两篇论文 DOI/作者/来源哈希/许可证
/input/primary-material.json     # 第一篇正文段落（paragraph_id→text）
/input/secondary-material.json   # 第二篇正文段落
/input/secondary-publisher.xml   # 第二篇 JATS XML（可选核对）
```

`corpus-manifest.json`（示意）：

```json
{
  "doi": "10.1000/EXAMPLE-PRIMARY",
  "title": "Example Primary Paper",
  "authors": ["A. Author", "B. Author"],
  "papers": [
    {"role": "primary", "doi": "10.1000/EXAMPLE-PRIMARY", "title": "Example Primary Paper"},
    {"role": "secondary", "doi": "10.1000/EXAMPLE-SECONDARY", "title": "Example Secondary Paper"}
  ]
}
```

`primary-material.json`（示意）：

```json
{"p1": "We prepared Resin-A and Resin-B.", "p2": "Resin-A outperformed Resin-B on tensile strength."}
```

`secondary-material.json`（示意）：

```json
{"p1": "Resin-A was also evaluated under humidity.", "p2": "Under humidity Resin-B performed better than Resin-A."}
```

## 2. 调用流程（示意）

```bash
# 1. 探明输入
python /skills/weekly-skill/scripts/harbor_case.py inspect --case /input/case.json --input-dir /input

# 2. 全模式递归入库
python /skills/weekly-skill/scripts/kg_engine.py ingest --input-dir /input --out /app/work/corpus.json

# 3. Agent 按 paragraph_index 直接写 /app/output/result.json（含 nodes/edges/alignment/sources/uncertainty/change_records）

# 4. 宽容提及接地 + 同名检测
python /skills/weekly-skill/scripts/kg_engine.py align --result /app/output/result.json --corpus /app/work/corpus.json --out /app/work/alignment_report.json

# 5. 一键 4 模式真查询并回写
python /skills/weekly-skill/scripts/kg_engine.py query --auto --write-back --result /app/output/result.json --corpus /app/work/corpus.json --out /app/output/query_results.json

# 6. 闭世界审计 + GraphML/JSON 导出
python /skills/weekly-skill/scripts/kg_engine.py audit --result /app/output/result.json --corpus /app/work/corpus.json --out /app/output/audit_report.json --graphml /app/output/knowledge_graph.graphml --graph-json /app/output/graph.json

# 7. 契约终检
python /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json
```

## 3. 示意 result.json（节选）

```json
{
  "case_id": "EXAMPLE-CASE-000",
  "status": "completed",
  "knowledge_graph": {
    "nodes": [
      {"id": "n1", "name": "Resin-A", "entity_type": "material",
       "sources": [{"source_id": "primary", "paragraph_id": "p1", "quote": "Resin-A",
                    "surface_form": "Resin-A", "stance": "self", "evidence_kind": "direct"}]},
      {"id": "n2", "name": "Resin-B", "entity_type": "material",
       "sources": [{"source_id": "primary", "paragraph_id": "p1", "quote": "Resin-B",
                    "surface_form": "Resin-B", "stance": "self", "evidence_kind": "direct"}]},
      {"id": "n3", "name": "Resin-A", "entity_type": "material",
       "sources": [{"source_id": "secondary", "paragraph_id": "p1", "quote": "Resin-A",
                    "surface_form": "Resin-A", "stance": "self", "evidence_kind": "direct"}]}
    ],
    "edges": [
      {"id": "e1", "source": "n1", "target": "n2", "relation": "outperform",
       "condition": "tensile strength, primary sample",
       "sources": [{"source_id": "primary", "paragraph_id": "p2",
                    "quote": "Resin-A outperformed Resin-B on tensile strength",
                    "stance": "self", "evidence_kind": "direct"}]}
    ]
  },
  "alignment": {
    "merges": [{"canonical_id": "n1", "merged_surface_forms": [{"surface_form": "Resin-A", "node_id": "n3"}],
                "merge_basis": "same full name Resin-A, same material family (synthetic example)"}],
    "do_not_merge": []
  },
  "queries": [],
  "sources": [{"locator": "primary/p2", "quote": "Resin-A outperformed Resin-B on tensile strength", "kind": "evidence"}],
  "uncertainty": [],
  "change_records": [{"action": "fill", "reason": "synthetic example only"}],
  "artifacts": ["corpus.json", "query_results.json", "audit_report.json", "graph.graphml"]
}
```

## 4. 示意输出片段

`query --auto --write-back` 回写后的 `queries`（示意）：

```json
[
  {"id": "q1", "type": "compare", "status": "ok", "count": 1,
   "result": {"edges": [{"id": "e1", "relation": "outperform", "cross_paper": false,
                         "condition": "tensile strength, primary sample"}]}},
  {"id": "q2", "type": "path", "status": "ok", "count": 1},
  {"id": "q3", "type": "neighborhood", "status": "ok", "count": 1},
  {"id": "q4", "type": "alias", "status": "ambiguous", "count": 1,
   "result": {"alias_candidates": [{"normalized_name": "resin a", "node_ids": ["n1", "n3"]}]}}
]
```

`audit` 的两级严重度（示意）：

```json
{"valid": false, "stats": {"HARD_ERROR": 0, "REVIEW_WARN": 1, "ADVISORY_WARN": 0},
 "problems": [{"rule": "ambiguous_same_name_unmerged", "severity": "REVIEW_WARN",
               "detail": "same normalized name 'resin a' across nodes ['n1', 'n3']: not merged and not in do_not_merge"}]}
```

> 再次说明：以上节点、关系、DOI 与结果均为**合成示意**，不是任何真实案例的正式输出。
