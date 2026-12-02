---
name: pdf-document-structure-parsing
description: 面向论文、报告和扫描文档的可验证 PDF 结构解析。适用于全文提取、双栏/多栏阅读顺序、标题作者单位摘要、章节、公式、表格、图片、脚注、参考文献及页码和 bbox 证据链任务；保留原始 Unicode，支持 OCR 降级、逐单元格表格输出和逐页视觉复核。
---

# PDF 文献结构解析

## 目标与底线

交付可复核的结构化全文，而不是“看起来正常”的连续文本。完整性、原文保真和证据链优先于自动修复数量。

- 全文、章节、表格、公式、图题、脚注和参考文献均需保留；页眉、页脚、边注和页码只能分离，不能静默删除。
- 每个内容块、表格、公式、图片和表格单元格均须给出 PDF 页码、bbox 或无法定位的明确原因。
- 保留原始 Unicode、数字、单位、上下标线索和公式编号；不得凭常识补字、改数值或生成未经核对的 LaTeX。
- 自动输出不是视觉正确性的证明。正式 `success` 前必须打开关键页 PNG 并完成复核队列。
- 不得把公开样例或合成数据当作平台正式案例答案。

## 1. 读取任务与输入

1. 阅读 `/input/case.json`、`/input/task.md` 和实际附件；保存 `case_id` 与原始 `output_contract` 字段。
2. 检查 PDF 页数、加密状态、页面尺寸、文字层和可用工具。工作文件写入 `/app/work`，最终文件写入 `/app/output`。
3. 先读取 [references/output_schema.md](references/output_schema.md)，再决定字段和文件名。
4. 若案例另有明确输出要求，保留其字段；本 Skill 的结构化文件作为证据附件补充，不能替换用户要求的交付物。

## 2. 推荐的一键流水线

```bash
python3 /skills/weekly-skill/scripts/run_pipeline.py \
  --input /app/work/source.pdf \
  --case /input/case.json \
  --outdir /app/output \
  --work /app/work/pdf-pipeline
```

流水线依次执行解析、表格提取、必要 OCR、关键页渲染和守恒验证，并生成 `result.json`。`partial` 是合法状态：它表示仍有 OCR 或视觉复核未完成，不得为追求表面完成而改写为 `success`。

若需分步排查，按以下顺序运行：

```bash
python3 scripts/parse_pdf.py --input source.pdf --outdir output/parsed --work work/parser
python3 scripts/extract_tables.py --input source.pdf --structure output/parsed/structure.json --outdir output/table_extraction
python3 scripts/validate_parse.py --parsed output/parsed --tables output/table_extraction --report output/validation_report.json
```

核心解析只要求 Poppler 与 Python 标准库。pdfplumber 缺失时，表格脚本使用 Poppler 坐标回退，而不是终止整个任务。回退结果仍须视觉复核。

## 3. 内容清单与阅读顺序

逐页建立 `raw_lines.jsonl`，每条原始行具有稳定 `line_id`、文本和 bbox。每条原始行必须满足且仅满足一种去向：

1. 保留在正文阅读顺序中；
2. 分离到 `marginalia.jsonl`；
3. 由 OCR 覆盖的无文字层页，在 OCR 记录中单独标明。

`content_inventory.json` 对照每页原始行、正文行、分离行、块类型和图片数。`validate_parse.py` 检查守恒，不允许“程序成功但内容已丢失”。

多栏页面默认采用“跨栏区→左栏自上而下→右栏自上而下→跨栏区”的顺序。宽标题、通栏图、通栏表和脚注不得被栏切分强行截断。遇到旋转页、三栏、跨栏框或不规则布局时，打开页面 PNG 核对，并在复核记录中说明调整。

必须显式检查：

- 标题、作者、单位、摘要；
- 多级章节及标题编号；
- 正文段落与跨页衔接；
- 行内公式、独立公式和公式编号；
- 图、图题、图注及图片位置；
- 表、表题、表注、单位和单元格；
- 脚注、尾注、参考文献；
- 页眉、页脚、页码、旋转边注。

## 4. 前置元数据与章节

`front_matter.json` 输出候选字段而非权威元数据。标题可依据首页大字体文本合并多行，但必须排除旋转侧注、页眉和 arXiv 标识。作者与单位需结合页面复核；不得把第二行标题误作作者，也不得把机构名误作正文。

`sections.json` 使用 `S001` 等稳定 ID，记录标题、层级、父节点、起始页、标题证据和正文证据。仅正则匹配不足时，以版面和上下文复核，不得把正文中的问题编号一律提升为章节。

## 5. 公式与特殊字符

`formulas.json` 至少保存：

- `raw_unicode_text`；
- `equation_number`；
- `special_characters`；
- `subscript_superscript_candidates`；
- `possible_glyph_loss`；
- 页码、bbox 和证据 ID。

默认 `latex=null`。字体 ToUnicode 映射可能丢失希腊字母或数学符号；出现只剩运算符、空符号或异常替换字符时，必须渲染页面。只有实际查看 PNG 后才能填写 `reviewed_unicode_text`。LaTeX 只能在逐字符核对后作为附加视图提供，原始 Unicode 不得覆盖。

## 6. 表格

优先使用 pdfplumber 的全网格和题注引导区域，输出：

- `tables.json` 中的矩阵 `cells`；
- 逐单元格 `cell_records`：行列号、文本、bbox、来源行；
- Markdown、CSV、HTML 三种可读视图；
- 表题、bbox、策略、跨行跨列状态和 `review_required`。

坐标回退先聚合同基线物理行，再由重复栏间距形成矩阵。找不到可靠栏界时保留 `unresolved_table_captions`，不得把若干独立文本行冒充表格。

跨行、跨列和续表不能由普通矩阵自动证明。默认 `span_status=not_inferred_requires_visual_review`。跨页表只有存在明确的同表确认、各页预览和合并计划时，才运行：

```bash
python3 scripts/merge_table_parts.py --tables output/table_extraction --plan work/merge-plan.json --outdir output/merged_tables
```

合并后保留原分表 ID、各页 bbox 和复核状态。

## 7. 图片与图题

`layout_elements.json` 来自 `pdftohtml -xml`，其坐标必须缩放到 PDF 点坐标系。`figures.json` 将图题与观察到的图片 bbox 关联。矢量图或无法关联的图保留 `caption_only_vector_or_unresolved`，不得伪造图片框。

图内流程、轴标签和数值若任务要求转写，应另行 OCR 或人工核对；图题存在不代表图内信息已完整提取。

## 8. OCR 与扫描件

低文字密度页自动进入 OCR 队列：

```bash
python3 scripts/ocr_pages.py --input source.pdf --pages 3,7 --lang auto --outdir output/ocr
```

OCR 文本保留 `engine=l2_fallback`、语言、置信度和逐行 bbox。OCR 不可用或低置信时，状态保持 `partial` 并列出页码。不得用通用语言模型想象扫描页正文。

## 9. 实际视觉复核与结果更新

打开流水线生成的 `previews/page-XXXX.png`。至少复核首页、所有低文字层页、公式页、图题页、表格页和末页；长文档可增加随机页。

将实际观察写入 `reviews.json`，再运行：

```bash
python3 scripts/apply_review.py \
  --parsed /app/output/parsed \
  --tables /app/output/table_extraction \
  --reviews /app/work/reviews.json \
  --report /app/output/review_report.json
python3 scripts/validate_parse.py --parsed /app/output/parsed --tables /app/output/table_extraction --report /app/output/validation_report.json
python3 scripts/update_result.py --output-dir /app/output
```

`reviewer` 只能是实际发生的 `agent_visual_review` 或 `human_review`。脚本记录复核，但不能证明 PNG 已被查看；Agent 不得批量伪造确认。修正公式时保留原始文本和修正后文本。

## 10. 最终交付与异常

最低交付集合：

- 用户 `output_contract` 要求的文件；
- `result.json`；
- `document.md`、`structure.json`、`evidence.jsonl`；
- `raw_lines.jsonl`、`marginalia.jsonl`、`content_inventory.json`；
- `front_matter.json`、`sections.json`、`formulas.json`、`figures.json`；
- `tables.json` 及 Markdown/CSV/HTML；
- 关键页 PNG、`review_report.json`、`validation_report.json`。

加密 PDF、缺字、旋转页、扫描页、工具缺失和未决表格按 [references/troubleshooting.md](references/troubleshooting.md) 处理。完成标准与反例见 [references/evaluation.md](references/evaluation.md)。

## 11. 提交前机械自检

```bash
python3 scripts/validate_parse.py --parsed /app/output/parsed --tables /app/output/table_extraction --report /app/output/validation_report.json
python3 scripts/audit_claims.py --claims /app/work/claims.json --evidence /app/output/parsed/evidence.jsonl --report /app/output/claim_audit.json
```

另需确认：

- `case_id` 正确，原 `output_contract` 字段未丢失；
- 无凭据、Token、内部日志或开发路径泄漏；
- 所有警告均已处理或显式列入 `uncertainties`；
- 未把合成/公开回归结果写成平台正式得分；
- `status` 与实际验证、OCR 和复核状态一致。
