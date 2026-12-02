---
name: nanopub-assertion-extraction-verified
description: >
  把科研论文/材料中的结论段落拆成可独立判断真假的原子断言（主语-谓词-宾语），逐条绑定最小充分证据片段、原文位置与来源元数据，
  强制角色隔离（curator 只入 :pubinfo；论文作者与 DOI 只入 :provenance）、受控谓词映射（ro:/biolink:/cito:/sio:/schema:）与
  evidence_type/conditions，并一键容错导出规范四命名图 TriG + JSON-LD 1.1（未接地断言自动隔离到 rejected_claims[]）。
  用于"Nanopublication/断言拆解/证据绑定/来源追溯/结构化导出"类任务；纯翻译、润色、写稿不触发。
---

# Nanopublication（V4）：原子断言 + 证据接地 + 四命名图容错导出

一句话流程：**probe → 取全文 → DeepSeek 直接写 `/app/output/result.json` → export → verify_contract**。
不强制手写中间 JSON：`/app/work/units.json` 只是可选位置坐标，可直接跳过。

## 1. 触发与输入（自适应）
- 触发：断言拆分 / 逐条可验证结论 / 证据绑定 / 来源元数据 / Nanopublication / 结构化断言导出。
- 输入：`/input/case.json`（`case_id`+`output_contract`，必须逐字段覆盖）、`/input/task.md`、真实材料（PDF/MD/TXT/JSON/JATS XML/.bib/.ris/.tex/.yaml）。**以 `/input/` 下真实文件为准，绝不硬编码文件名。**
- 第一步探明输入与推荐路由：
```bash
python /skills/weekly-skill/scripts/nanopub_toolkit.py probe --input-dir /input --case /input/case.json
```
- 落骨架 + 兜底探测（可选）：`python /skills/weekly-skill/scripts/harbor_case.py inspect --case /input/case.json --input-dir /input`
  、`python /skills/weekly-skill/scripts/harbor_case.py scaffold /app/output`

## 2. 命令树（核心，短）
```bash
# 1) 取全文到 /app/work/source.txt（唯一事实源）
python /skills/weekly-skill/scripts/harbor_case.py extract-pdf <pdf路径> --out /app/work/source.txt   # PDF
#   非 PDF 文本：直接复制/合并到 /app/work/source.txt（不重写内容）
# 2) 可选位置坐标（只切句子位置，不产出断言内容）
python /skills/weekly-skill/scripts/nano_split.py /app/work/source.txt --out /app/work/units.json
# 3) DeepSeek 按第 3 节直接写 /app/output/result.json（逐字段覆盖 output_contract）
# 4) 预检（两级严重度，不阻塞导出）
python /skills/weekly-skill/scripts/nano_check.py /app/output/result.json --source /app/work/source.txt --vocab /skills/weekly-skill/resources/relation_vocab.json --out /app/work/qa_report.json
# 5) 一键容错导出：接地→隔离 rejected→四命名图 TriG + JSON-LD 1.1→audit-trig
python /skills/weekly-skill/scripts/nanopub_toolkit.py export --result /app/output/result.json --source /app/work/source.txt --out-dir /app/output
# 6) 契约终检（case_id 值+类型、output_contract 递归齐备、sources/uncertainty/change_records、status）
python /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json
```
`export` 与 `build` 等价；`audit-trig` 可单独复跑：`python /skills/weekly-skill/scripts/nanopub_toolkit.py audit-trig /app/output/nanopub.trig`。

## 3. 断言规则（拆得细 / 对得上 / 追得回 / 读得懂）
- **原子化**：一条断言 = 一个主语 + 一个受控关系 + 一个宾语；并列/因果/转折各拆一条。多从句复合只发非阻塞 `ADVISORY_WARN`（`nano_split` 的 `compound_hint` / `nano_check` 的 `compound_assertion`）。
- **受控谓词**：`relation` 必须取 `resources/relation_vocab.json` 的 `relations[].value`；导出时映射为 `ro:/biolink:/cito:/sio:/schema:` 受控 IRI（见 `resources/predicate_map.json`）。
- **evidence**：`quote` 为逐字最小片段（跨行连字符/希腊字母/上下标宽容归一后必须能在 source.txt 找到）；`locator` 给页码/段落/句子；`kind`=direct|indirect。
- **evidence_type**（V4）：`direct_evidence`=原文直接陈述；`inference`=多句/图表综合推论；`citation_background`=引用背景/前人工作。**conditions**：保留细胞系/剂量/时间点/比较对象/in vitro-in vivo；未报告写 `not_reported`。
- **诚实三档**：`status`=reported|inferred|unverified；统一标记 `[MISSING: author_confirm]`/`not_reported`/`[CITATION_NEEDED]`/`[UNREADABLE]`/`indeterminate`/`ambiguous`。result.json 顶层 `status`=completed|partial|unverifiable|refused（非 completed 必填 `status_detail`）。

## 4. result.json 最小结构（字段以 case.json 的 output_contract 为准）
```json
{
  "case_id": "<与 /input/case.json 完全一致，含类型>",
  "status": "partial|completed|unverifiable|refused",
  "status_detail": "<非 completed 时说明>",
  "nanopublications": [
    {"id": "a1", "source_id": "s1", "subject": "抑制剂X", "predicate": "抑制", "object": "肿瘤生长",
     "relation": "inhibits", "conditions": "in A549 cells (p<0.05)", "evidence_type": "direct_evidence",
     "evidence": {"quote": "X significantly inhibited tumor growth in A549 cells", "locator": "p3 / para2 / sent2", "kind": "direct"},
     "status": "reported", "confidence_basis": ["原文直接陈述", "p<0.05"]}
  ],
  "sources": [{"id": "s1", "title": "题名", "authors": ["作者1"], "year": 2023, "identifiers": {"doi": "10.xxxx/yyyy"}, "material_path": "/input/paper.pdf"}],
  "uncertainty": [{"item": "…", "reason": "…", "handling": "…"}],
  "change_records": [{"action": "…", "reason": "…"}]
}
```
数组键兼容 `nanopublications`/`claims`/`assertions`（export 自动识别）。

## 5. 导出硬约束（角色隔离 + 四命名图）
- **角色隔离**：顶层 curator 只写 `:pubinfo`（`pav:createdBy`）；论文原作者与来源 DOI 只写 `:provenance`（`prov:wasDerivedFrom` / `dct:source` / `schema:author`）。curator 不得混入 provenance。
- **四命名图**：`:Head`（`np:Nanopublication` + `np:hasAssertion/hasProvenance/hasPublicationInfo`）、`:assertion`、`:provenance`、`:pubinfo`，全部非空。
- **容错**：未通过接地的单条断言自动隔离到 `/app/output/rejected_claims.json`（含 reason/overlap），其余照常生成 `nanopub.trig` + `nanopub.jsonld`（JSON-LD 1.1）；`audit-trig` 自动检查大括号平衡、4 图非空、前缀完备。
- `--skip-grounding` 可跳过接地（材料确实无文本层时使用，并在 uncertainty 说明）。

## 6. 失败与边界
- 材料缺失/无法读取 → `status=refused` + `status_detail`，交人工。
- 扫描件无文字层 → `status=partial`，`uncertainty` 标注需 OCR 页。
- 证据跨图表/无法定位 → `evidence_type=inference`，说明图表位置。
- 断言与证据冲突 → 不写事实，写入 `uncertainty` 并保留两条原文供人工裁决。
- 预算不足 → 先落已完成的部分 result.json（`status=partial`）与已生成的 `nanopub.trig`/`rejected_claims.json`，增量完善。

## 7. 自检
```bash
python /skills/weekly-skill/scripts/nanopub_toolkit.py self-test
```
字段字典见 `resources/assertion_schema.json`；完整规则与局限见 `README.md`、`CHECKLIST.md`；合成示例见 `examples/minimal_example.md`。
