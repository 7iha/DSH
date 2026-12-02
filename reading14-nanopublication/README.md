# Nanopublication Skill（阅读14）

把科研论文段落拆成可独立判断真假的**原子断言**，逐条绑定最小充分证据片段、原文位置与来源元数据，并一键导出**规范四命名图 TriG + JSON-LD 1.1**。核心差异点：严格角色隔离、受控谓词、证据接地容错与两级严重度审计。

## 架构

```
probe（自适应探测输入/推荐路由）
   ↓
source.txt（唯一事实源，PDF 走 harbor_case extract-pdf）
   ↓
（可选）nano_split → units.json（只切句子位置坐标）
   ↓
DeepSeek 直接写 /app/output/result.json（覆盖 output_contract）
   ↓
nano_check（预检：两级严重度） → export/build（接地→rejected→TriG+JSON-LD→audit-trig）
   ↓
verify_contract（契约终检）
```

| 文件 | 作用 |
|-|-|
| `SKILL.md` | Agent 调用入口与工作流 |
| `scripts/nanopub_toolkit.py` | 核心引擎：probe / export / build / audit-trig / self-test |
| `scripts/nano_split.py` | 确定性句子/段落/页切分 + 复合句提示 |
| `scripts/nano_check.py` | 断言预检（两级严重度，不删内容） |
| `scripts/verify_contract.py` | 递归契约校验（case_id 值+类型、output_contract、traceability、status） |
| `scripts/harbor_case.py` | 共享 helper：inspect/scaffold/extract-pdf/validate（兜底） |
| `resources/assertion_schema.json` | 字段字典 |
| `resources/relation_vocab.json` | 受控关系词表 + predicate_uri |
| `resources/predicate_map.json` | relation → 受控 RDF 谓词 IRI 映射 |
| `examples/minimal_example.md` | 合成示意 EXAMPLE（非正式结果） |

## 依赖与安装

- Python 3.8+，**全部脚本优先标准库**；无硬依赖。
- PDF 抽取可选第三方（缺失时优雅降级到下一后端）：`PyMuPDF` → `pdfplumber` → `pypdf/PyPDF2` → `pdftotext` CLI。
- 运行期路径统一为 `/input`、`/app/work`、`/app/output`、`/skills/weekly-skill`，不写本机绝对路径。

## 运行

```bash
# 环境自检（合成示例，端到端）
python scripts/nanopub_toolkit.py self-test

# 探明输入与推荐路由
python scripts/nanopub_toolkit.py probe --input-dir /input --case /input/case.json

# 一键导出（未接地断言自动进 rejected_claims.json）
python scripts/nanopub_toolkit.py export --result /app/output/result.json \
    --source /app/work/source.txt --out-dir /app/output

# 单独复跑 TriG 审计
python scripts/nanopub_toolkit.py audit-trig /app/output/nanopub.trig

# 契约终检
python scripts/verify_contract.py --case /input/case.json --result /app/output/result.json
```

每个脚本均 `argparse + --help`；`SKILL.md` 中的命令与脚本 `--help` 逐字一致。

## 关键方法（V4 核心引擎）

1. **角色隔离**：顶层 curator 仅写入 `:pubinfo`（`pav:createdBy`）；论文原作者与来源 DOI 仅写入 `:provenance`（`prov:wasDerivedFrom` / `dct:source` / `schema:author`）。`audit-trig` 会检测 curator 泄漏进 provenance（CRITICAL_REVIEW）。
2. **原子化 + 受控谓词**：多从句复合断言只发非阻塞 `ADVISORY_WARN`；`relation` 强制映射 `ro:/biolink:/cito:/sio:/schema:` 受控 IRI；保留 `evidence_type`（direct_evidence/inference/citation_background）与 `conditions`。
3. **一键容错导出**：直接读 `/app/output/result.json`（兼容 `nanopublications`/`claims`/`assertions`）；宽容跨行连字符、希腊字母（α↔alpha）、上下标（CO₂↔CO2）后做引文接地；未接地单条自动隔离入 `rejected_claims[]`，其余照常生成四命名图 TriG + JSON-LD 1.1；自动 `audit-trig`（大括号平衡、4 图非空、前缀完备）。

## 两级严重度（杜绝假阳性阻塞）

| 级别 | 含义 | 退出码 | 处置 |
|-|-|-|-|
| `HARD_ERROR` | 客观硬错：契约字段缺失、占位符泄漏、relation 越界、重复断言、TriG 结构破坏 | rc=1 | 修正/隔离 |
| `CRITICAL_REVIEW` | 启发式疑似：证据未接地、evidence_type 缺失、conditions 缺失、角色隔离疑似 | rc=0 | 只提示，导出时自动隔离未接地项 |
| `ADVISORY_WARN` | 打磨项：复合句、指代词、近重复、缺 confidence_basis、schema_version | rc=0 | 只提示 |

审计只读/只写报告，**绝不删除正确内容**。

## 局限

- 不实现 Trusty URI 哈希签名（`--trusty-id` 为占位命名空间标识，仅用于稳定 IRI）。
- 不调用真实推理引擎；subject/predicate/object 语义仍由 DeepSeek 产出，脚本只做确定性校验与导出。
- `relation=other` 自动降级为 `schema:mentions`（需 notes 说明）。
- PDF 表格/跨页图证据定位依赖抽取文本；扫描件无文本层时建议 `--skip-grounding` 并在 uncertainty 标注 OCR。
- 未实现 RDF 解析器级 TriG 语法验证（rdflib 可选）；`audit-trig` 为确定性文本级检查（大括号平衡、图结构、前缀、角色隔离）。

## 维护信息

- Schema 版本：`assertion_schema.json` / `relation_vocab.json` 均为 `2.0`。
- 更新受控词表时，请同步修改 `relation_vocab.json`（value/definition/predicate_uri）与 `predicate_map.json`（map 优先）。
- 变更脚本参数时，务必同步 `SKILL.md` 命令与 `--help` 文本，保持一致。
- 提交前自检：`python -m py_compile scripts/*.py`、`scripts/nanopub_toolkit.py self-test`、清理 `__pycache__`/`*.pyc`。
