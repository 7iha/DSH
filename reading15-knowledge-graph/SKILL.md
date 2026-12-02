---
name: literature-knowledge-graph-v4
description: >
  把两篇独立论文（JATS/JSON/XML/MD/TXT/PDF 等）抽成带证据、可查询、可复核的最小知识图谱：
  全模式递归入库与同篇多格式隔离、直连 result.json 的宽容提及接地、一键 4 模式真查询回写、
  闭世界审计与 GraphML/JSON 导出、递归契约终检。用于“文献知识图谱构建/实体关系抽取/来源绑定/图谱查询/跨篇对齐”；
  纯翻译、润色、写稿、画图不触发。
---

# 文献知识图谱构建（阅读15）V4：抽取 + 对齐 + 证据绑定 + 真查询 + 审计导出

目标四件事：**抽得准**（实体真实出现在论文里）、**连得对**（关系类型/方向/适用条件与原文一致）、
**对得齐**（别名/缩写/同名正确处理，给合并依据与不得合并冲突）、**查得到、回得去**（每个节点/边回到 `source_id + paragraph_id + 原文短引`）。

## 1. 硬性事实边界（违反即错）
1. 位置标识是 **JATS `paragraph_id`**，**不是 PDF 页码**；禁止自建“第 1 页”。`page_1`/`pdf_page` 是伪造，`p1`/`p2` 是合法段落 ID。
2. **根 DOI/title/authors 只属第一篇**，不得套到第二篇；第二篇元数据只来自 manifest 对应条目。
3. 同一图谱保留**两篇**的节点/关系/来源；每节点/边用独立 `source_id` + `paragraph_id` + 原文真实子串 `quote`。
4. **不强迫别名合并**；不同论文的条件/样本/数值不得合成一个结论；相同方法/材料术语 ≠ 同一物理样品/模型实例/数据集/条件；**同篇多种文件格式不算跨篇证据**。
5. 正文行内公式/上下标已线性化；**不得**用 publisher XML 反向推断数值。

## 2. 命令树（短，直接落终稿，无需手写 query_specs.json）
```bash
# 1 探明输入（case_id、output_contract、真实文件路径）
python /skills/weekly-skill/scripts/harbor_case.py inspect --case /input/case.json --input-dir /input
# 2 全模式递归入库：产出 /app/work/corpus.json（sources/paragraph_index/duplicate_format_groups/warnings）
python /skills/weekly-skill/scripts/kg_engine.py ingest --input-dir /input --out /app/work/corpus.json
# 3 按 corpus.json 的 paragraph_index 直接撰写 /app/output/result.json（见第 4 节 schema）
# 4 宽容提及接地 + 跨篇同名检测（不阻塞，产出 alignment_report.json）
python /skills/weekly-skill/scripts/kg_engine.py align --result /app/output/result.json --corpus /app/work/corpus.json --out /app/work/alignment_report.json
# 5 一键 4 模式真查询并回写 result.json（Q1 跨篇分条件 compare / Q2 多跳 path / Q3 核心枢纽 neighborhood / Q4 跨篇同名 alias|verify_relation）
python /skills/weekly-skill/scripts/kg_engine.py query --auto --write-back --result /app/output/result.json --corpus /app/work/corpus.json --out /app/output/query_results.json
# 6 闭世界审计 + GraphML/JSON 导出（HARD_ERROR→rc=1；REVIEW_WARN/ADVISORY_WARN→rc=0）
python /skills/weekly-skill/scripts/kg_engine.py audit --result /app/output/result.json --corpus /app/work/corpus.json --out /app/output/audit_report.json --graphml /app/output/knowledge_graph.graphml --graph-json /app/output/graph.json
# 7 契约终检（case_id 值+类型、output_contract 全字段、sources/uncertainty/change_records、status）
python /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json
```

## 3. 两级严重度（审计只读不改，绝不删正确终稿）
- `HARD_ERROR`（rc=1，必须修）：契约字段缺失、`unmentioned_hallucinated_node`（<50% 词重叠）、`quote_not_grounded`/`quote_assigned_to_wrong_paper`、自环/悬空边、伪造 PDF 页码、DOI/标题/作者串篇、`merges`/`do_not_merge` 结构或引用错误、查询 <3 个。
- `REVIEW_WARN`/`ADVISORY_WARN`（rc=0，只提示复核）：50–75% 词重叠、同名未合并歧义、重复边、无结果查询未解释等。
- 修不掉的硬错 → 删除或降级该节点/边并写入 `uncertainty`，**不伪造证据**；超预算 → 先落 `status=partial` 的完整产物再增量完善。

## 4. result.json schema（直接写，不必先写私有 graph.json）
```json
{
  "case_id": "<与 /input/case.json 值+类型 100% 一致>",
  "status": "completed|partial|unverifiable|refused",
  "status_detail": "<非 completed 时说明原因与可人工接管位置>",
  "<output_contract 字段...>": "<覆盖每个契约字段>",
  "knowledge_graph": {"nodes": [], "edges": []},
  "alignment": {"merges": [], "do_not_merge": []},
  "queries": [],
  "sources": [{"locator": "primary/p2", "quote": "原文短引", "kind": "evidence"}],
  "uncertainty": [{"item": "未报告/无法判断/材料冲突", "reason": "...", "handling": "保留为未知/人工确认"}],
  "change_records": [{"action": "ingest→抽取→align→query→audit 修正", "reason": "..."}],
  "artifacts": ["corpus.json", "query_results.json", "audit_report.json", "knowledge_graph.graphml"]
}
```
`knowledge_graph` 可换成 `graph`/`kg`/顶层 `nodes`+`edges`（或 `entities`+`relations`），脚本自动解包。
节点必填：`id,name,entity_type,sources[]`；边必填：`id,source,target,relation,sources[]`。
证据绑定必填：`source_id,paragraph_id,quote,surface_form(节点),stance,evidence_kind`。
`entity_type ∈ researcher|material|method|task|metric|conclusion|other`；`relation ∈ use|compare|outperform|support|contradict|proposes|measured_by|other`。

## 5. 抽取/对齐/查询规则
- **抽得准**：`quote` 是逐字真实子串；`surface_form` 是原文字面表述；`stance=self` 只用于该文作者自述，综述/引述他人用 `stance=attributed`。
- **连得对**：只建有证据的关系；`outperform` 必须写明在什么样本/条件/指标上更优；共现/综述转述/推测不当直接证据（`evidence_kind=direct` vs `indirect`）。
- **对得齐**：别名/缩写/大小写/全简称合并写 `node.aliases` + `node.merge_basis` 并进 `alignment.merges[]`；拿不准就保留两个节点；同名不同物进 `alignment.do_not_merge[]` 给 `reason`；跨篇合并依据必须具体，不得仅凭字面相同。
- **查得到**：`query --auto --write-back` 自动执行 4 条真实查询并回写：Q1 跨篇分条件 `compare`、Q2 多跳证据 `path`、Q3 核心枢纽 `neighborhood`、Q4 跨篇同名 `alias`（多未合并实体→`status:ambiguous` 防静默合并；无候选→`verify_relation`，无证据→`indeterminate`）。
- 诚实标记统一：`[MISSING: author_confirm]`、`not_reported`、`[CITATION_NEEDED]`、`[UNREADABLE]`、`indeterminate`、`ambiguous`。

## 6. 失败与边界
- 材料缺失/无法读取 → `status=refused|partial` + `status_detail`，交人工，不补造数据。
- `corpus.json.warnings` 逐条「已修正」或「保留原因」写入 `change_records`。
- 跨篇冲突/同名歧义 → 不强行合并，进 `do_not_merge` 与 `uncertainty`，保留双方原文。

## 7. 示意输出
见 `examples/minimal_example.md`（**标注为合成 EXAMPLE**，不冒充正式结果）；schema 与词表见 `resources/`。
