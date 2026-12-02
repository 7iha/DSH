# 文献 PDF 结构化解析 Skill（V5）

把科研 PDF 解析成可复核的证据结构：双栏阅读顺序、章节/段落 IR、复杂表格、公式/题注、
参考文献、脚注与 OCR。所有原始行保留 `page`、`bbox`、`line id`；推断带 confidence，不猜补。

## 架构与一键产物

- `SKILL.md`：Agent 执行顺序，第一条命令先 scaffold `/app/output/result.json`。
- `scripts/pdf_parser_toolkit.py`：`probe / parse / render / selftest`。
- `scripts/validate_output.py`：契约与证据审计；硬错 rc=1，复核提示默认 rc=0。
- `scripts/verify_contract.py`：递归检查 `case_id`、全部 `output_contract` 字段和来源三元组。
- `scripts/harbor_case.py`：`inspect / scaffold / extract-pdf / validate`。
- `examples/minimal_example.md`：合成接口示例，不是正式案例结果。

`parse --out /app/output/parsed_document.json` 默认同时生成同目录的：
`full_text.md`、`layout_quality_report.md`、`tables.md`、`tables.html`。
可用 `--no-table-exports` 关闭后两者；`--report`、`--full-text` 可改变对应路径。

## 解析方法

1. **稀疏双栏守卫**：左右栏均需多行、足够垂直跨度与清晰中缝；通栏标题不参与误切。
2. **页眉页脚分类**：重复页边文本标 `chrome`，脚注、Note、题注、公式编号和续句受保护。
3. **三层表格**：PyMuPDF/pdfplumber 发现、矢量线几何、空白列对齐；表内行去重，续表仅作配对。
4. **覆盖率对账**：原生正文、OCR、chrome 分别计数；缺失原生行进 `recovered_fallback`，
   以 `pN-fallbackK` 成为最终 reading order 的一等证据行。覆盖率分母为原生 raw 字符与已提取
   正文字符的较大者，同时保留 `native_coverage_ratio`，不把 OCR 伪装成健康文字层。
5. **公式候选**：数学字符、编号、隔离和居中信号组合评分，只识别结构，不解释科学含义。
6. **OCR 后闭环**：OCR 完成后重新计算栏、reading order、覆盖率，再构建 IR 与全部文本导出。

## document IR

顶层 `document` 由**最终** `reading_order` 构建：

- `sections[]`：`section_id/level/number/title/page/bbox/line_ids/paragraph_ids/confidence`。
- `paragraphs[]`：`para_id/section_id/page_start/page_end/bbox/line_ids/text/raw_lines/`、
  `continued_from/continues_on/confidence`。`raw_lines[]` 逐项保留 line id、页、bbox、来源和原始文本。
- `captions[]`、`footnotes[]`、`references[]`、`front_matter_candidates[]`、`uncertainties[]`。
- `line_roles`：每个原始行到 IR 对象的显式映射，供全文生成与核回。

标题由编号、精确命名、字号/粗体信号判定；层级是候选，不是确定语义。段内仅按栏、垂直间距、
缩进与续行信号分组。跨页段保持独立对象，只建立双向续接链接；不会跨页静默拼接，也不会把
`cross-` + `page` 擅改为 `crosspage`。段和参考文献的 `text` 仅等于各自原始行文本以 LF join，
规则同时写在 `text_join`；不做去连字符、拼写修正或空白规范化。

仅在观察到 `References/参考文献` 节后拆分 `[1]`、`1.`、`1)` 等候选条目。无编号的段落仍保留，
生成 `uncertain=true` 的参考候选并记录原因；不能把候选边界当成已验证的书目解析。
`front_matter_candidates` 是首个节前的标题/作者/单位候选，不等于权威元数据。

## OCR

```bash
python scripts/pdf_parser_toolkit.py parse paper.pdf --ocr-pages auto --ocr-lang eng
# 中文与英文混排（需本机已安装对应 tesseract 语言包）
python scripts/pdf_parser_toolkit.py parse paper.pdf --ocr-pages auto --ocr-lang chi_sim+eng
```

Tesseract TSV 按 `page_num/block_num/par_num/line_num` 聚合成真实 OCR 行，不再一词一行。
行文本按 `word_num` 和横坐标 join，bbox 为词框并集，保存平均/最小/最大 conf、`word_ids`、
逐词来源和 TSV 行列键。与原生文字重叠的词被保守排除并记录 omitted id，其余非重叠词保留；
原生乱码行绝不删除。OCR 不可用、命令失败或零新增行都会留下页级 `page_uncertainties`，
并进入 `document.uncertainties` 与质量报告；没有 OCR 成功结果时不虚构识别文本。

## 表格与 full_text.md 生成规则

`tables.md` 和 `tables.html` 逐表保存 `id/page/bbox/continues_prev/paired_with/method` 及原始
cell 字符串，不推测表头、不合并单元格、不改值。HTML 对单元格与元数据做 HTML 转义；Markdown
只转义 `|`、以 `<br>` 表示换行，完整原值始终在 JSON `rows` 中。

`full_text.md` 保留 `<<<PAGE n>>>`，按每页最终 reading order 消费 IR：
- 输出 `[SECTION]`、`[PARAGRAPH]`、`[CAPTION]`、`[FOOTNOTE]`、`[REFERENCE]`、
  `[FRONT_MATTER]` 标签及 page/bbox/line ids/confidence，下接原始行 LF join。
- 跨页段在各页只输出该页片段，并显示 `continued_from/continues_on`。
- 表格在首个 cell 锚点输出一次，公式在原行锚点输出一次；表内行/公式行不再作为正文重复。
- chrome 不进入正文；没有几何的恢复行在页尾保留，无法归类的行以 `[UNCLASSIFIED]` 保留。

## 运行、审计与契约

```bash
python /skills/weekly-skill/scripts/harbor_case.py scaffold /app/output --case /input/case.json
python /skills/weekly-skill/scripts/pdf_parser_toolkit.py probe --input-dir /input
python /skills/weekly-skill/scripts/pdf_parser_toolkit.py parse /input/paper.pdf --out /app/output/parsed_document.json
python /skills/weekly-skill/scripts/validate_output.py /app/output/result.json --case /input/case.json --structure
python /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json
```

直接从 IR/表格/公式对象填 `output_contract`，不要手工维护大型中间 JSON。`--structure` 默认读取
`/app/output/parsed_document.json`，也接受 `--parsed` 指定路径。不存在页、显式不存在 line id、
契约字段/类型错误是硬错；quote 不完全匹配仅 `CRITICAL_REVIEW`，默认 rc=0，允许合理简写进入复核。
可选 `source_mapping` 列表或字典中的 locator/line id 也会核验，但不对自由文本格式作苛刻假设。

## 依赖、自检与限制

Python 3.8+；推荐 PyMuPDF，可选 pdfplumber、pypdf/PyPDF2、pdftotext。渲染 OCR 需要
`pdftoppm+tesseract`；缺依赖会降级并报告。运行：

```bash
python -m py_compile scripts/*.py
python scripts/pdf_parser_toolkit.py selftest
python arena_eval/product-arena-08-3027d350/test_synthetic_e2e.py
```

纯逻辑自检覆盖 OCR 聚合、非重叠、IR 层级/续接/参考文献和表格转义。`arena_eval` 测试用
PyMuPDF 即时生成明确标注为合成的两页双栏 PDF，并实际调用 parse；它不冒充平台固定案例或正式分数。
复杂合并单元格、多层表头、图中公式、极端中缝和无 bbox 后端仍需人工视觉复核；标题、续段、
无编号参考文献均可能不确定。质量报告列出结构计数与全部 uncertain 项，不能把候选数当作准确率。
