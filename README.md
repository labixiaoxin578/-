# 合成最小示例

该示例全部使用虚构内容，仅用于开发回归，不是平台案例。

```bash
python3 -m pip install -r examples/minimal/requirements.txt
python3 examples/minimal/make_example.py --out /tmp/pdf-v2/synthetic.pdf
python3 scripts/run_pipeline.py \
  --input /tmp/pdf-v2/synthetic.pdf \
  --case examples/minimal/case.json \
  --outdir /tmp/pdf-v2/output \
  --work /tmp/pdf-v2/work
```

预期机械结果：3 页、7 个章节候选、2 个独立公式、1 个图片题注、1 张 3×2 表格。公式 2 的 Poppler 文字映射会丢失希腊字母和关系符号，因此必须打开第 2 页 PNG 复核。流水线初次状态为 `partial`，这是正确行为。

## 无 pdfplumber 回退

可在隔离环境中不安装 pdfplumber，再运行 `extract_tables.py --structure ...`。当前合成夹具的回退结果应与增强路径同为：

```text
Column A | Column B
10 %     | 20 %
30 %     | 40 %
```

该结果只证明此夹具的回退能力，不代表所有无框线表格均可自动恢复。
