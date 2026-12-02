# 质量检查清单（kg_engine.py 机器规则 + 人工补充项）

`kg_engine.py audit` 是机器可执行部分；每条 problem 有 `rule` 与严重级：
`HARD_ERROR`（rc=1，必须清零）、`REVIEW_WARN`/`ADVISORY_WARN`（rc=0，逐条说明处理）。
审计只读不改：即便有硬错也照常导出 GraphML + JSON，绝不删正确终稿。

## A. 机器规则（kg_engine.py audit / align）

### 闭世界端点
| rule | 严重级 | 说明 |
|-|-|-|
| self_loop | HARD_ERROR | 自环边（source == target） |
| edge_endpoint_missing | HARD_ERROR | 边缺 source/target |
| edge_source_not_found / edge_target_not_found | HARD_ERROR | 悬空边（端点不存在） |
| duplicate_node_id / duplicate_edge_id | HARD_ERROR | id 重复 |

### 提及/引文接地（宽容标准化：α↔alpha、CO₂↔CO2、连字符/复数）
| rule | 严重级 | 说明 |
|-|-|-|
| unmentioned_hallucinated_node | HARD_ERROR | 节点提及 <50% 词重叠 |
| mention_partially_grounded | REVIEW_WARN | 50–75% 词重叠，提示复核 |
| quote_not_grounded | HARD_ERROR | 引文在声称段落找不到 |
| quote_assigned_to_wrong_paper | HARD_ERROR | 引文在另一篇找到（DOI/来源串篇信号） |
| quote_review | REVIEW_WARN | 词重叠 ≥75% 但非逐字子串 |
| paragraph_not_found | HARD_ERROR | source_id/paragraph_id 不存在 |

### 伪造 PDF 页码（只拦真实伪造）
| rule | 严重级 | 说明 |
|-|-|-|
| fabricated_pdf_page | HARD_ERROR | `page_1`/`pdf_page`/`page1` 等；**不**误伤 `p1`/`p2` |

### DOI 串篇
| rule | 严重级 | 说明 |
|-|-|-|
| doi_cross_paper_contamination | HARD_ERROR | 证据绑定带另一篇的 DOI/标题/作者 |

### 对齐（merge + do_not_merge）
| rule | 严重级 | 说明 |
|-|-|-|
| merges_not_list / do_not_merge_not_list | HARD_ERROR | alignment 两键必须是数组 |
| merge_canonical_missing / merge_canonical_not_found | HARD_ERROR | 合并目标缺失/不存在 |
| merge_basis_missing / merge_forms_empty / merge_form_missing | HARD_ERROR | 合并依据/被合并表述缺失 |
| conflict_node_missing / conflict_node_not_found / conflict_reason_missing | HARD_ERROR | 不得合并记录缺失/引用不存在 |
| ambiguous_same_name_unmerged | REVIEW_WARN | 同名未合并且未进 do_not_merge（防静默合并） |

### 查询
| rule | 严重级 | 说明 |
|-|-|-|
| queries_empty / queries_less_than_three | HARD_ERROR | 实际执行查询 <3 |
| query_not_object / query_field_missing | HARD_ERROR | 查询记录缺 id/type |
| query_no_result_unexplained | REVIEW_WARN | 无结果未标 unresolved/note |

### 契约（verify_contract.py）
- case_id 值 + 类型与 case.json 100% 一致（str≠int 即 HARD_ERROR）。
- output_contract 全部字段递归齐备。
- result.json 含 `sources`/`uncertainty`/`change_records`（list）与诚实 `status`。

## B. 人工补充项（脚本无法替代语义判断）
1. **抽得准**：每个节点是论文里真实出现的对象，不是常识补全；`surface_form` 与 `quote` 逐字复制原文。
2. **连得对**：关系类型、方向与原文一致；`outperform` 必须带 `condition`。
3. **对得齐**：合并必须有 `merge_basis`；同名不同物必须进 `do_not_merge`；不强迫别名合并。
4. **跨篇纪律**：两篇条件/样本/数值不得合成一条边或一个结论；同篇多格式不算跨篇证据。
5. **根元数据归属**：根 DOI/title/authors 属第一篇，不套第二篇。
6. **位置标识**：只用 JATS `paragraph_id`；禁止自建 PDF 页码。
7. **三档一致**：`direct`=原文直接陈述；`indirect`=多句/图表综合；未报告写 `uncertainty`。
8. **作者自述 vs 他人转述**：`stance=self` 只用于该文作者主张；引述他人用 `attributed`。

## C. 判定结论
- `audit.valid=true`（HARD_ERROR=0）+ `verify_contract.valid=true` + 人工项全过 → 可交付。
- 有 HARD_ERROR → 修到清零；确实无支撑 → 删除/降级该节点或边，写 `uncertainty`，不伪造。
- 有 REVIEW_WARN/ADVISORY_WARN → 逐条给「已修正」或「保留原因」，写 `change_records`。
