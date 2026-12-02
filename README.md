# PDF 文献结构解析 Skill

本仓库对应“阅读01｜文献文档解析”作品。

## 获取完整作品

完整、保持正确目录结构的作品文件为 **`github-upload.zip`**。请下载该 ZIP 并解压，解压后可看到：

- `SKILL.md`：Skill 入口与执行说明；
- `scripts/`：解析、表格、OCR、验证和复核脚本；
- `references/`：字段契约、评价协议和异常处理；
- `examples/minimal/`：合成最小示例；
- `src/reproduce.py`：可复现入口；
- `requirements.txt`：依赖说明。

仓库根目录的 `SKILL.md` 可直接在线阅读。若其他散落文件与 ZIP 内文件存在差异，以 `github-upload.zip` 中的完整目录结构为准。

## 使用

解压后阅读 `SKILL.md`，或运行：

```bash
python3 src/reproduce.py --input source.pdf --case case.json --outdir output --work work
```

本作品不包含平台固定案例的预制答案，也不宣称官方评分。
