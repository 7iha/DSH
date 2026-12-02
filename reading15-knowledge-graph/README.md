# 文献知识图谱构建（阅读15）Skill — V4 版

把两篇独立论文（JATS/JSON/XML/MD/TXT/PDF 等）抽成**能回到原文、能机器校验、能查询导出**的最小知识图谱。相比纯提示词路线，本 Skill 的确定性引擎直接作用于 `/app/output/result.json`，不要求 Agent 先手写私有中间 JSON 再二次搬运。

## 架构与命令树（低摩擦）

```text
1  inspect    python /skills/weekly-skill/scripts/harbor_case.py inspect --case /input/case.json --input-dir /input
2  ingest     python /skills/weekly-skill/scripts/kg_engine.py ingest --input-dir /input --out /app/work/corpus.json
3  (Agent)    按 corpus.json 的 paragraph_index 直接撰写 /app/output/result.json（含 nodes/edges、alignment、sources/uncertainty/change_records）
4  align      python /skills/weekly-skill/scripts/kg_engine.py align --result /app/output/result.json --corpus /app/work/corpus.json --out /app/work/alignment_report.json
5  query      python /skills/weekly-skill/scripts/kg_engine.py query --auto --write-back --result /app/output/result.json --corpus /app/work/corpus.json --out /app/output/query_results.json
6  audit      python /skills/weekly-skill/scripts/kg_engine.py audit --result /app/output/result.json --corpus /app/work/corpus.json --out /app/output/audit_report.json --graphml /app/output/knowledge_graph.graphml --graph-json /app/output/graph.json
7  终检        python /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json
```

核心脚本：

- `scripts/kg_engine.py`：`ingest`（全模式递归入库 + `duplicate_format_groups`）、`align`（宽容提及接地 + 跨篇同名检测）、`query`（`--auto --write-back` 一键 4 模式真查询）、`audit`（闭世界端点 + 零伪造页码 + 零 DOI 串篇 + GraphML/JSON 导出）。
- `scripts/verify_contract.py`：递归校验 `case_id` 值+类型、`output_contract` 字段齐备、`sources/uncertainty/change_records` 与诚实 `status`。
- `scripts/harbor_case.py`：兜底工具（`inspect`/`scaffold`/`extract-pdf`/`validate`）。

## 输入自适应

`ingest --input-dir /input` 递归扫描 `/input/` 下真实文件（`.json/.xml/.md/.txt/.bib/.ris/.tex/.yaml/.yml/.csv/.pdf`），按内容与文件名识别 manifest（`doi/title/authors/source_hash/license`）与材料正文，不硬编码文件名。根级 `doi/title/authors` **只归第一篇**；第二篇元数据只来自 manifest 对应条目。同篇多格式（如 `secondary-material.json` + `secondary-publisher.xml`）记入 `duplicate_format_groups`，绝不当跨篇证据。

## 两级严重度

- `HARD_ERROR`（rc=1）：契约字段缺失、`unmentioned_hallucinated_node`（<50% 词重叠）、`quote_not_grounded`、`quote_assigned_to_wrong_paper`、自环/悬空边、伪造 PDF 页码（`page_1`/`pdf_page`，**不**误伤合法 JATS 段落 ID `p1`/`p2`）、DOI/标题/作者串篇、`merges`/`do_not_merge` 缺失或引用不存在、查询少于 3 个。
- `REVIEW_WARN` / `ADVISORY_WARN`（rc=0，只提示不删内容）：50–75% 词重叠、同名未合并歧义、重复边、无结果查询未解释等启发式疑似项。

审计**只读不改**：即便有 `HARD_ERROR` 也照常导出 GraphML + JSON，绝不 Fail-Closed 删终稿。

## 依赖与安装

- 全部脚本仅依赖 Python 3 标准库（`json/os/re/argparse/hashlib/unicodedata/xml.etree`）。
- PDF 文本抽取为可选增强：优先尝试 `PyMuPDF`→`pdfplumber`→`pypdf/PyPDF2`，缺失时优雅降级并在 `corpus.json.warnings` 如实报告，绝不编造文本。
- 运行期路径统一 `/input`、`/app/work`、`/app/output`、`/skills/weekly-skill`，不写本机绝对路径。

## 诚实标记与边界

统一使用：`[MISSING: author_confirm]`、`not_reported`、`[CITATION_NEEDED]`、`[UNREADABLE]`、`indeterminate`、`ambiguous`；`status ∈ completed|partial|unverifiable|refused`。位置永远是 JATS `paragraph_id`，不是 PDF 页码；正文行内公式/上下标已线性化，不得用 publisher XML 反向推断数值。

## 限制与维护

- 跨篇「同一概念」只做候选检测与显式记录，**不自动强制合并**；同名不同物必须进 `do_not_merge`。
- 相同方法/材料术语不等于同一物理样品/模型实例/数据集/实验条件；跨篇数值不得合成一个结论。
- 维护：词表在 `resources/*.json`，schema 在 `resources/graph_schema.json`，示例见 `examples/minimal_example.md`。
