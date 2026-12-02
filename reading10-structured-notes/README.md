# 文献总结与结构化笔记 Skill（Reading · 阅读10）

把真实科研论文变成「章节对齐 + 字段化论文卡片 + 可检索知识点 + 可机器复核来源锚点」的
结构化笔记。核心设计目标：**低摩擦、输入自适应、两级严重度、诚实边界**。

## 架构

```
/input/case.json + 论文材料 (PDF/MD/TXT/JSON/JATS XML)
        │
        ▼
[inspect]  harbor_case.py inspect        # 探明 case_id/output_contract/材料路径
        │
        ▼
[outline]  notes_engine.py outline       # 确定性切分锚点层（唯一机器步骤）
        │      每段 -> section_id / para_id / [char_start,char_end) / sha256(12)
        ▼
[DeepSeek 直写终稿]  result.json + structured_notes.md
        │      每条标 provenance_role / preconditions / not_reported
        ▼
[audit-notes]  notes_engine.py audit-notes   # 两级审计（只报不删）
        │      HARD_ERROR(rc=1) vs CRITICAL_REVIEW/ADVISORY_WARN(rc=0)
        ▼
[verify_contract]  verify_contract.py        # 递归契约兜底
```

- **取消强制中间 JSON**：不要求 Agent 先手写私有 `notes_draft.json` 再搬运；中间文件只作为
  可选工作区产物（`/app/work/`），终稿直接写 `/app/output/`。
- **输入自适应**：`outline` 自动读 MD/TXT/JSON/JATS XML/PDF（PDF 按可用后端自动降级），
  绝不硬编码单一文件名/结构。
- **两级严重度**：`audit-notes` 只对真实不存在锚点、编造引文（verbatim 词重叠 <35%）、
  契约错报 `HARD_ERROR`；疑似数字位序颠倒（`41` vs `14`）与跨节数值矛盾报 `CRITICAL_REVIEW`
  （rc=0，不误杀合理改写）。
- **诚实边界**：统一标记 `not_reported` / `[MISSING: author_confirm]` / `[CITATION_NEEDED]` /
  `[UNREADABLE]` / `indeterminate` / `ambiguous`；`status ∈ completed|partial|unverifiable|refused`。

## 依赖与运行

- Python 3.8+，标准库优先（`argparse/json/hashlib/re/unicodedata/xml.etree`）。
- PDF 抽取为可选第三方：`PyMuPDF(fitz)` 或 `pdfplumber` 或 `pypdf/PyPDF2` 或系统
  `pdftotext`。均缺失时会如实报错并列出尝试过的后端，不伪造文本。
- 运行期路径统一：输入 `/input`、工作区 `/app/work`、输出 `/app/output`、Skill
  `/skills/weekly-skill`（脚本不写本机绝对路径）。

典型调用（命令与脚本 `--help` 逐字一致）：

```bash
python /skills/weekly-skill/scripts/harbor_case.py inspect --case /input/case.json --input-dir /input
python /skills/weekly-skill/scripts/notes_engine.py outline --input-dir /input --out /app/work/outline.json --out-md /app/work/outline.md
# DeepSeek 直写 /app/output/result.json 与 /app/output/structured_notes.md
python /skills/weekly-skill/scripts/notes_engine.py audit-notes --result /app/output/result.json --outline /app/work/outline.json --contract /input/case.json --out /app/work/audit_report.json
python /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json
```

## 局限与异常处理

- 扫描件（无文字层）：`status=partial`，记录需 OCR 页；平台提供 OCR 时先 OCR 再走同一流程。
- 加密/权限受限/无法打开 PDF：`status=refused`，写 `status_detail` 交人工，不猜内容。
- 双栏错序/标题检测失败：`outline` 只是候选结构，以人工阅读校正为准，差异记入 `change_records`。
- 短引改写（非 verbatim）弱接地只提示 `ADVISORY_WARN`；只有显式 `quote`/`citation` 且词重叠
  <35% 才判编造引文 `HARD_ERROR`。
- 审计只读不改，绝不 Fail-Closed 删除终稿。

## 维护信息

- 版本：V4（对应 BUCT P1 V4 方法论「阅读10」核心引擎）。
- 字段语义与核验边界见 `resources/field_dict.md`；无标题检出回退模板见
  `resources/notes_template.md`；示意卡片见 `resources/example_card.json`。
- 修改脚本后请跑：`python -m py_compile scripts/*.py` 与各脚本 `--help`，并保证
  `SKILL.md` 中的命令与 `--help` 逐字一致。
