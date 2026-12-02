# 文献翻译 Skill（Reading · 阅读03）

把真实科研文献翻译成可复核的双语对照结果，围绕赛题四个核心问题提供确定性机器保障：
**术语稳、段落全、关系准、可核验**。

## 架构（低摩擦、直连真实输入/输出）
命令树很短，Agent 只做"翻译"这一件创造性工作，其余全部由确定性脚本完成：

```
inspect ──> segment（单命令：切段 + 6类占位符 + 锁定术语表）
        ──> 逐节直译（直接写 /app/output/result.json）
        ──> render（还原占位符，生成 bilingual_translation.md）
        ──> verify（两级严重度直审终稿）
        ──> verify_contract.py（递归契约兜底）
```

| 文件 | 作用 |
|---|---|
| `SKILL.md` | 触发条件、命令树、result.json schema、失败边界 |
| `scripts/translation_pipeline.py` | 核心引擎：`segment` / `chunks` / `verify` / `render` |
| `scripts/verify_contract.py` | 递归校验 case_id + output_contract + sources/uncertainty/change_records + status |
| `scripts/harbor_case.py` | 共享兜底 helper：`inspect` / `scaffold` / `extract-pdf` / `validate` |
| `examples/minimal_example.md` | 合成示意 EXAMPLE（非正式答案） |

## 核心引擎（V4）
1. **单命令预处理 `segment --out-glossary`**：自动探测 `/input/` 下 MD/TXT/JSON/JATS XML/PDF；
   按语义边界切段并分配稳定 `para_id`+`page`+`section`；一步完成 6 类无冲突占位符
   （`[[CODE]]`/`[[MATH]]`/`[[URL]]`/`[[CITE]]`/`[[REF]]`/`[[NUM]]`）保护脆弱内容；
   同时抽取初始锁定术语表（化学式 verbatim 保护）。
2. **逐节批量直译**：携带锁定术语表直接写 `/app/output/bilingual_translation.md` 与
   `/app/output/result.json`（覆盖标题/摘要/正文/图注/结论），不强制私有中间 JSON 搬运。
3. **直审终稿 `verify --target result.json`**：
   - 精确 `fractions.Fraction` SI 单位换算（`°C↔K` 等；等价单位改写 → `REVIEW_WARN`，
     量级错误 → `HARD_ERROR`）；
   - 同段跨组数值调换拦截；
   - 段号双射、占位符守恒、锁定术语一致性、否定/限定漂移检查。
4. **两级严重度**：`HARD_ERROR` rc=1（阻塞）、`REVIEW_WARN` rc=0（只提示不删除内容）；
   `--strict` 提供 0/1/2 退出码。

## 依赖与安装
- 仅 Python 3 标准库（`argparse/json/re/fractions`）。无需 pip 安装。
- PDF 提取按可用性自动降级：`PyMuPDF(fitz)` → `pdfplumber` → `pypdf/PyPDF2` →
  系统 `pdftotext`；均缺失时如实报错并提示 OCR，绝不猜字。

## 运行路径约定
运行时统一使用：`/input`（输入）、`/app/work`（工作区）、`/app/output`（终稿）、
`/skills/weekly-skill`（Skill 安装目录）。不写本机绝对路径。

## 局限
- 占位符掩码、术语抽取、数量提取均为**确定性启发式**，不是语义判断；`verify` 的
  WARN 项只供人工复核，不冒充"错误定论"。
- 千分位/小数点逗号按英文千分位解析（`1,000`）；欧洲小数逗号（`2,35`）需人工注意。
- 扫描件无文字层、公式/表格为图片时需 OCR/读图，读不出的位置标 `[UNREADABLE]` 并写
  `uncertainty`，不编造。

## 维护信息
- 术语口径、占位符规则、SI 单位表集中在 `scripts/translation_pipeline.py` 顶部常量，
  可复用改造成新学科词表。
- 状态枚举统一 `completed|partial|unverifiable|refused`；诚实标记统一
  `[MISSING: author_confirm]`/`not_reported`/`[CITATION_NEEDED]`/`[UNREADABLE]`/
  `indeterminate`/`ambiguous`。
