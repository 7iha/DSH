# 最小调用示例（合成示意 EXAMPLE）

> 本文档全部输入、路径、数值与输出均为**合成示意**，只说明接口，不是正式案例结果。

## 1. 假定输入

`/input/case.json`：
```json
{
  "case_id": "SYNTHETIC-DEMO-000",
  "output_contract": {
    "full_text": "",
    "sections": [{"section_id": "", "level": 0, "heading": "", "page": 0}],
    "tables": [{"id": "", "rows": [[""]]}]
  }
}
```
`/input/paper.pdf`：合成两页双栏论文，含编号章节、一个表格和一个编号公式。

## 2. 完整调用

```bash
# 1) 先落骨架，避免超时零交付
python /skills/weekly-skill/scripts/harbor_case.py scaffold /app/output --case /input/case.json

# 2) 探明输入并路由
python /skills/weekly-skill/scripts/harbor_case.py inspect --case /input/case.json --input-dir /input
python /skills/weekly-skill/scripts/pdf_parser_toolkit.py probe --input-dir /input --out /app/work/probe.json

# 3) 解析；自动生成 full_text.md、tables.md、tables.html 与质量报告
python /skills/weekly-skill/scripts/pdf_parser_toolkit.py parse /input/paper.pdf \
  --out /app/output/parsed_document.json

# 4) 直接按 output_contract 从 document IR 写 result.json，无手工大中间 JSON
# 5) 审计；--structure 默认读取上面的 parsed_document.json
python /skills/weekly-skill/scripts/validate_output.py /app/output/result.json --case /input/case.json --structure
python /skills/weekly-skill/scripts/verify_contract.py --case /input/case.json --result /app/output/result.json
```
扫描件在 parse 后加 `--ocr-pages auto`；中文混排加 `--ocr-lang chi_sim+eng`。

## 3. 合成 document IR 片段

```json
{
  "document": {
    "sections": [{"section_id": "s1", "level": 1, "number": "1", "title": "Introduction", "page": 1, "bbox": [40, 80, 180, 92], "line_ids": ["p1-l1_0"], "paragraph_ids": ["p0001"], "confidence": "medium"}],
    "paragraphs": [{"para_id": "p0001", "section_id": "s1", "page_start": 1, "page_end": 1, "bbox": [40, 100, 250, 124], "line_ids": ["p1-l2_0"], "text": "A synthetic sentence.", "raw_lines": [{"line_id": "p1-l2_0", "page": 1, "text": "A synthetic sentence."}], "continued_from": null, "continues_on": null, "confidence": "medium"}],
    "references": [],
    "uncertainties": []
  }
}
```
段落 `text` 仅为原始行 LF join；跨页续接通过 ID 链接，连字符不自动恢复。

## 4. 合成 result.json

```json
{
  "case_id": "SYNTHETIC-DEMO-000",
  "status": "completed",
  "status_detail": "synthetic interface example only",
  "full_text": "<<<PAGE 1>>>\n[SECTION id=s1 level=1 number=1 page=1 lines=p1-l1_0]\n1 Introduction",
  "sections": [{"section_id": "s1", "level": 1, "heading": "Introduction", "page": 1}],
  "tables": [{"id": "t1_1", "rows": [["Group", "Value"], ["A", "12.4"]]}],
  "sources": [{"locator": "p1", "line_id": "p1-l1_0", "quote": "1 Introduction"}],
  "uncertainty": [],
  "change_records": [{"action": "parse_and_fill", "reason": "synthetic example"}],
  "artifacts": ["parsed_document.json", "full_text.md", "tables.md", "tables.html", "layout_quality_report.md"]
}
```

## 5. 合成 full_text.md 片段

```markdown
<<<PAGE 1>>>
[SECTION id=s1 level=1 number=1 page=1 bbox=40,80,180,92 lines=p1-l1_0 confidence=medium]
1 Introduction
[PARAGRAPH id=p0001 section=s1 continued_from=- continues_on=- page=1 lines=p1-l2_0]
A synthetic sentence.
[TABLE id=t1_1 page=1 bbox=40,200,250,250 continues_prev=false paired_with=-]
| Group | Value |
| A | 12.4 |
[FORMULA id=f1_1 page=1 line=p1-l4_0 eq=1]
E = mc2 (1)
```
表格与公式各在锚点出现一次；相同内容在独立表格导出中复用是有意设计，不是正文重复。
