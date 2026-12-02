# 质量检查清单（两级严重度）

`nano_check.py` 与 `nanopub_toolkit.py audit-trig` 是机器可执行部分；每条规则带 `rule` id 与严重级。

- `HARD_ERROR`（rc=1）：客观硬错，必须修正或隔离。
- `CRITICAL_REVIEW`（rc=0）：启发式疑似，只提示，不阻塞；导出时未接地断言自动隔离。
- `ADVISORY_WARN`（rc=0）：打磨项，只提示。
- 审计只读/只写报告，**绝不删除正确内容**。

## A. nano_check.py（断言预检）

| rule | 严重级 | 说明 |
|-|-|-|
| root_not_object | HARD_ERROR | 导出文件根不是 JSON 对象 |
| assertions_empty | HARD_ERROR | assertions/claims 缺失或为空 |
| missing_field | HARD_ERROR | 缺必填字段（id/subject/predicate/object/relation/evidence/status） |
| relation_not_in_vocab | HARD_ERROR | relation 不在 relation_vocab.json |
| invalid_status | HARD_ERROR | status 不是 reported/inferred/unverified |
| invalid_evidence_type | HARD_ERROR | evidence_type 不是 direct_evidence/inference/citation_background |
| invalid_evidence_kind | HARD_ERROR | evidence.kind 不是 direct/indirect |
| evidence_quote_empty / evidence_locator_empty | HARD_ERROR | quote/locator 为空 |
| placeholder_leak | HARD_ERROR | 主体/谓词/宾语/notes 含 TODO/TBD/FIXME/待补充 |
| duplicate_assertion | HARD_ERROR | subject/relation/object/conditions 完全相同 |
| evidence_not_in_source | CRITICAL_REVIEW | quote 宽容归一后仍找不到；导出时自动进 rejected_claims[] |
| evidence_type_missing | CRITICAL_REVIEW | 缺 evidence_type 三分类 |
| conditions_missing | CRITICAL_REVIEW | reported 断言缺 conditions/qualifier（可能过宽） |
| other_relation_unexplained | CRITICAL_REVIEW | relation=other 但 notes 未说明 |
| compound_assertion | ADVISORY_WARN | 疑似多从句复合，建议拆分（非阻塞） |
| anaphoric_entity | ADVISORY_WARN | 主语/宾语是指代词 |
| near_duplicate | ADVISORY_WARN | 仅限定条件不同，确认是否合并 |
| source_metadata_incomplete | ADVISORY_WARN | 来源缺 id/title/year 或标识符 |
| invalid_polarity / locator_weak / confidence_basis_missing / missing_schema_version | ADVISORY_WARN | 打磨项 |

## B. nanopub_toolkit.py audit-trig（导出后）

| rule | 严重级 | 说明 |
|-|-|-|
| brace_mismatch | HARD_ERROR | TriG 大括号不平衡 |
| missing_graph | HARD_ERROR | 缺少 :Head/:assertion/:provenance/:pubinfo 之一 |
| empty_graph | HARD_ERROR | 四命名图任一为空 |
| undeclared_prefix | HARD_ERROR | 使用未声明前缀 |
| curator_in_provenance | CRITICAL_REVIEW | curator 名称出现在 :provenance（应只在 :pubinfo） |
| provenance_not_grounded | CRITICAL_REVIEW | :provenance 缺 prov:wasDerivedFrom 回源 |

## C. verify_contract.py（契约终检）

| rule | 严重级 | 说明 |
|-|-|-|
| case_id_missing_in_case / case_id_missing_in_result | HARD_ERROR | case_id 缺失 |
| case_id_mismatch | HARD_ERROR | case_id 值与类型不一致 |
| contract_field_missing / contract_field_null | HARD_ERROR | output_contract 字段缺失或为 null |
| sources/uncertainty/change_records _missing | HARD_ERROR | traceability 字段缺失 |
| invalid_status | HARD_ERROR | 顶层 status 不在 completed/partial/unverifiable/refused |
| placeholder_leak | HARD_ERROR | result.json 含 TODO/TBD/FIXME/待补充 |
| status_detail_missing | CRITICAL_REVIEW | 非 completed 但缺 status_detail |
| honest_markers_used | ADVISORY_WARN | 检测到合法诚实标记（仅提示） |

## D. 人工补充项（脚本无法替代语义判断）

1. 每条断言真的只有一个主语-一个关系-一个宾语？并列/因果是否已拆开？
2. quote 是否已缩到最短且仍支撑断言？是否把整段摘要当一条证据？
3. `evidence_type`：直接证据 / 推论 / 引用背景是否分对？不得把推断写成 direct_evidence。
4. 限定保留：细胞系/剂量/时间点/比较对象是否进了 conditions？in vitro 与 in vivo 有没有混淆？
5. 主体方向：relation 方向（A→B）与原文是否一致？
6. 逐字保真：数字、单位、上下标、希腊字母、缩写是否逐字复制，没有"顺手修正"？
7. 来源去重：同一论文/版本只记一条 source；多条断言用 source_id 指向它。
8. 角色隔离：curator 只入 :pubinfo；论文原作者/DOI 只入 :provenance。

## E. 判定结论

- `qa_report.valid=true`（HARD_ERROR=0）+ `audit-trig.valid=true` + `verify_contract.valid=true` + 人工项通过 → 可交付。
- 有 HARD_ERROR → 修正；确实修不掉的（无支撑证据）→ 交给 export 自动隔离进 `rejected_claims[]`，不伪造证据。
- 有 CRITICAL_REVIEW/ADVISORY_WARN → 逐条给出「已修正」或「保留原因」，写进 `change_records`。
