# 输出字段与证据契约

所有坐标均为 PDF 点坐标，原点位于页面左上角，格式为 `[x0, y0, x1, y1]`。页码为从 1 开始的 PDF 物理页码，不等于论文印刷页码。

## 核心文件

| 文件 | 必需内容 | 完整性要求 |
|---|---|---|
| `document.md` | 按阅读顺序排列的结构化全文 | 不删除正文、表题、公式、脚注或参考文献 |
| `structure.json` | 每页尺寸、布局、块、原始行与分离边缘内容 | 块 ID、行 ID 唯一，块行集合与阅读顺序一致 |
| `evidence.jsonl` | `evidence_id`、页码、bbox、类型、原文 | 每个内容块均有可回溯记录 |
| `raw_lines.jsonl` | Poppler 原始行及 bbox | 原始行只能进入正文或 marginalia，不能凭空消失 |
| `marginalia.jsonl` | 被分离的重复页眉、页脚、页码、边注 | 保存原文、页码和 bbox |
| `content_inventory.json` | 每页行数、块数、类型、图片数、低文字层状态 | 与原始行和阅读顺序计数一致 |
| `front_matter.json` | 标题、作者、单位、摘要候选及证据 | 候选状态；视觉复核前不得称权威元数据 |
| `sections.json` | 章节 ID、标题、层级、父节点、证据 | 子节点父 ID 必须存在，内容证据有效 |
| `formulas.json` | 原始 Unicode、编号、特殊字符、上下标候选 | 默认 `latex=null`，字体映射风险可追踪 |
| `figures.json` | 图题、标签、图片 bbox、定位状态 | 矢量或未定位图必须显式说明 |
| `review_queue.json` | 待复核项、页码、原因、状态 | 复核后保留记录，不直接删除历史 |
| `tables.json` | 表格矩阵、单元格证据、题注和策略 | 行列数与单元格记录一致，未决题注单列 |
| `result.json` | 原案例字段、状态、附件、来源、异常、验证 | 保留 `case_id` 和原 `output_contract` 字段 |

## 表格单元格

`cell_records` 的每项包括：

- `row_index`、`column_index`：从 1 开始；
- `text`：原始或经实际视觉复核修正的文本；
- `bbox`：无法定位时为 `null`，不得编造；
- `source_row_band` 或 `source_line_id`：来源信息；
- `rowspan`、`colspan`：未识别时保守填 1；
- `span_status`：默认 `not_inferred_requires_visual_review`。

逻辑行展开必须设置 `logical_row_expansion=true`。跨页合并必须保留 `part_table_ids`、`pdf_pages`、`bbox_by_page` 和复核计划。

## 复核记录

每项复核至少包含：

```json
{
  "item_type": "formula",
  "item_id": "p0002-eq02",
  "preview": "/app/output/previews/page-0002.png",
  "decision": "corrected",
  "reviewer": "agent_visual_review",
  "corrected_text": "实际打开 PNG 后观察到的文本",
  "notes": "具体说明原提取缺失或错误之处"
}
```

`decision` 只能为 `confirmed` 或 `corrected`。不得使用批量生成的空说明、虚构 PNG 路径或不存在的 `human_review`。

## 状态定义

- `success`：机械验证无误，且无未处理警告、低文字层缺页或待复核项；
- `partial`：已生成可用证据文件，但仍有 OCR、定位、表格或视觉复核未完成；
- `failed`：核心解析失败，无法形成要求的全文证据文件。

工具返回码为 0 不等于 `success`。官方评分状态与本地解析状态是不同字段，不得混用。
