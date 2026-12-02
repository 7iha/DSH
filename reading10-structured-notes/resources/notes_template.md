<!-- 结构化笔记模板（回退模板，EXAMPLE）
     仅当 notes_engine.py outline 未能检测到任何章节标题时使用。
     使用规则：
     1) 章节必须按论文自身的章节/论证顺序列写，禁止套用通用摘要模板；
     2) 每一条论断都要带锚点（section_id/para_id/char_start/sha256 或 locator）+ quote；
     3) 无法判断/未报告的内容写 not_reported / [CITATION_NEEDED] 等诚实标记，不写成事实。
-->

# 论文结构化笔记（示例，非正式答案）

- 论文标识：`<题名> / <作者> / <年份> / <DOI 或来源>`
- 阅读日期：`<YYYY-MM-DD>`
- 状态：`draft`（可继续修改）

## 论文卡片（字段化，可跨论文并排比较）

| 字段 | 内容 | 锚点 | provenance_role |
|-|-|-|-|
| research_question | `<研究问题>` | `<para_id>` | author_work / cited_prior_work / inferred |
| data | `<数据/样本/来源>` | `<para_id>` | ... |
| method_conditions | `<方法与成立条件>` | `<para_id>` | ... |
| main_findings | `<主要发现，含数值/变量>` | `<para_id>` | ... |
| limitations | `<局限/未报告项，写 not_reported>` | `<para_id>` | ... |

## 章节笔记（按原文顺序）

### `<原文章节标题>`（`section_id`，p?–p?）
- 目的/主旨：`<...>`（锚点：`<para_id>`）
- 方法/数据：`<...>`（锚点：`<para_id>`）
- 主要结果：`<...>`（锚点：`<para_id>`）
- 结论/承接：`<...>`（锚点：`<para_id>`）
- 前提条件 preconditions：`<... 或 not_reported>`

## 知识点清单（可检索条目）

| id | 类型 | 术语（含缩写/同义） | 定义/结论 | 锚点 | 置信度 | preconditions |
|-|-|-|-|-|-|-|
| kp-001 | concept | `<术语>` | `<...>` | `<para_id>` | reported / inferred / unknown | `<...>` |

## 来源锚点
- 主锚点格式：`section_id` + `para_id` + `[char_start, char_end)` + 12 位 `sha256` 前缀（由 outline 生成）。
- 页锚点格式：`p3`、`p3 para2`、`p3-p5`、`p4 Table 2`、`p6 Fig.3`、`第3页第2段`。
- 每条来源回链后需经 `audit-notes` 两级复核。
