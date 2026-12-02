# 字段字典（field dictionary，供 Agent 与人工复核使用）

本字典定义本 Skill 产出的结构化笔记字段语义、取值约束与核验方式。
`machine` = 可由脚本机械判定；`human` = 必须由人工/模型对照原文确认，不可伪造。

## 0. 通用诚实/来源字段（每条笔记尽量携带）

| 字段 | 语义 | 约束 | 核验 |
|-|-|-|-|
| `provenance_role` | 该条知识来自 `author_work`（作者成果）/ `cited_prior_work`（引文前人工作）/ `inferred`（由原文推断） | 三选一 | machine |
| `preconditions` | 让该结论成立的前提条件（人群、温度、剂量、模型假设等） | 缺失写 `not_reported`，不猜测 | human |
| `not_reported` | 原文未报告/无法判断项列表 | 统一标记，不写成事实 | human |
| `confidence` | `reported` / `inferred` / `unknown` | 三档 | human |

锚点字段：`section_id` / `para_id` / `char_start` / `char_end` / `sha256`（由
`notes_engine.py outline` 生成）为主锚点，`locator`（`p3` / `p3 para2` / `p4 Table 2` /
`第3页第2段`）与 `quote`（原文逐字短引）为辅。

## 1. 论文卡片 paper_card（统一字段，支持跨论文并排比较）

| 字段 | 语义 | 约束 | 核验 |
|-|-|-|-|
| `research_question` | 论文要回答的研究问题/假设 | 优先引原文问题句；未明说写 `not_reported` | human |
| `data` | 数据来源、样本量、时间/地理/物种范围、单位 | 数字与单位逐字保真 | human |
| `method_conditions` | 方法 + 让结论成立的前提条件 | 区分「原文报告」与「由原文推断」 | human |
| `main_findings` | 主要发现，含关键数值、效应量、显著性 | 数值与符号不"顺手修正" | human |
| `limitations` | 作者声明的局限与未报告项 | 未报告写 `not_reported` | human |
| `comparability_note` | 与其他论文可比的维度（样本/方法/指标） | 简短、可复用 | human |

## 2. 章节笔记 section_notes（章节对齐，不套通用模板）

| 字段 | 语义 | 核验 |
|-|-|-|
| `section_id` | 与 `outline` 一致的章节 id | machine |
| `heading` | 原文章节标题，逐字保留 | machine |
| `purpose` / `methods` / `results` / `takeaway` | 该节目的/方法/结果/承接 | human |
| `locator` / `para_ids` | 回链位置（页 + 段落锚点） | machine（`audit-notes` 可查） |
| `preconditions` / `provenance_role` | 成立条件与来源角色 | human / machine |

## 3. 知识点清单 knowledge_points（可检索、去重、不矛盾）

| 字段 | 语义 | 约束 | 核验 |
|-|-|-|-|
| `id` | 稳定编号 `kp-001` | 唯一 | machine |
| `type` | `concept` / `variable` / `method` / `conclusion` | 四选一 | machine |
| `term` | 规范术语（首选原文首次出现形式） | 统一拼写 | human |
| `aliases` | 缩写/同义/变体列表 | 归并，避免重复条目 | human |
| `definition` | 定义或结论，逐字引用关键句 | 不把推断写成事实 | human |
| `locator` + `quote` + `para_id` | 回链位置与原文短引 | quote 可被机械核对 | machine |
| `confidence` | `reported` / `inferred` / `unknown` | 三档 | human |
| `preconditions` / `provenance_role` | 成立条件与来源角色 | 见第 0 节 | machine/human |

归并规则：同义术语先建 `aliases`，不另起条目；若两条结论彼此矛盾，保留两条并写入
`uncertainty`，不擅自删改。>10 条时才用 `dedup-knowledge` 出保条件去重报告（不删稿）。

## 4. 来源锚点 sources

| 字段 | 语义 | 核验 |
|-|-|-|
| `locator` | `p3` / `p3 para2` / `p3-p5` / `p4 Table 2` / `第3页第2段` | machine（页号解析） |
| `quote` | 原文短引（逐字） | machine（`audit-notes` 词重叠核对） |
| `kind` | `evidence` / `method` / `note` | machine |
| `para_id` / `section_id` / `char_start` / `char_end` / `sha256` | outline 锚点 | machine |

## 5. 置信度三档与诚实标记
- `reported`：原文明确报告；
- `inferred`：由原文合理推断，必须写推断依据；
- `unknown`：原文未报告或无法判断，写入 `uncertainty`。
- 统一诚实标记：`not_reported`、`[MISSING: author_confirm]`、`[CITATION_NEEDED]`、
  `[UNREADABLE]`、`indeterminate`、`ambiguous`；`status ∈ completed|partial|unverifiable|refused`。
