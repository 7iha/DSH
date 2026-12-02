# BUCT P1 · 科研阅读 Skill 作品集

本仓库收录 BUCT P1 科研阅读系列的 5 份可被 Agent 调用的 Skill。每份作品包含 `SKILL.md`、方法说明、可运行脚本与合成示例；不含密钥、隐藏案例答案或预生成测试结果。

| 题号 | 作品 | 目录 | 主要能力 |
|---|---|---|---|
| 阅读01 | 文献文档解析 | [reading01-pdf-parsing](reading01-pdf-parsing/) | 双栏阅读顺序、文档 IR、表格/公式、OCR、页码与 bbox 回溯 |
| 阅读03 | 文献翻译 | [reading03-literature-translation](reading03-literature-translation/) | 术语锁定、公式与引用占位保护、SI 单位与数值校验、双语输出 |
| 阅读10 | 文献总结与结构化笔记 | [reading10-structured-notes](reading10-structured-notes/) | 结构大纲、锚点回链、论文卡片、条件化知识抽取 |
| 阅读14 | Nanopublication | [reading14-nanopublication](reading14-nanopublication/) | 断言拆解、证据接地、受控词表、四命名图 TriG/JSON-LD |
| 阅读15 | 文献知识图谱构建 | [reading15-knowledge-graph](reading15-knowledge-graph/) | 多论文实体/关系抽取、跨篇对齐、证据查询、GraphML/JSON 导出 |

## 使用

进入任一目录阅读其 `SKILL.md`。脚本仅依赖 Python 标准库；可选 PDF/OCR/RDF 后端在缺失时会诚实降级并报告，不伪造结果。

## 说明

- 各作品的 `examples/minimal_example.md` 均为明确标注的合成示例，不是官方案例结果。
- 本仓库为参赛作品公开展示，链接无需登录即可访问。
