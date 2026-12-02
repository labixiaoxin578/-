# PDF 文献结构解析 Skill（整改版）

本作品将 PDF 转为带稳定 ID、页码、bbox、原始行守恒和视觉复核记录的结构化全文。重点处理双栏阅读顺序、前置元数据、章节、公式特殊字符、表格单元格、图片定位、脚注、参考文献和扫描件降级。

## 入口

- `SKILL.md`：Agent 执行流程。
- `scripts/run_pipeline.py`：一键运行与 `result.json`。
- `scripts/parse_pdf.py`：核心 Poppler 解析，无 Python 第三方依赖。
- `scripts/extract_tables.py`：pdfplumber 增强路径与坐标回退。
- `scripts/ocr_pages.py`：低文字层页 OCR。
- `scripts/apply_review.py`：记录实际 PNG 视觉复核与修正。
- `scripts/validate_parse.py`：守恒、证据、章节、公式、图片和表格机械检查。
- `references/`：字段契约、评价协议和异常处理。
- `examples/minimal/`：可重复生成的合成多元素 PDF。

## 开发验证范围

已在合成 PDF 上验证增强与无 pdfplumber 回退路径、完整视觉复核和结果状态更新；已在公开 BERT 论文上执行 16 页真实回归；已对无文字层 PDF 验证 OCR 不可用时的诚实降级。上述结果均为开发证据，不是平台正式案例成绩。

正式使用时应先阅读 `SKILL.md`，不得把样例内容写入正式案例答案。
