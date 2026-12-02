# PDF Factory CLI

双击本目录的 Start_GUI.cmd，或运行 .venv\Scripts\python.exe -m pdf_factory.gui 打开 Windows 界面。GUI 与 CLI 共用 input、output、任务清单和 SQLite 状态。可多选 PDF 导入，或扫描 input 批量导入。

“识别与校对”可进行本地预处理、RapidOCR 原版搜索化、MinerU 本地解析、DeepSeek OCR 与校对，以及恢复任务或重试选定分块。实际上传范围和预计费用显示在独立确认窗口中。“排版与导出”可选择来源页进行原位重建，也可输出原版式清晰版或 A4 流式版。“复核与文件”可查看异常，生成质量报告和打开成品。上方工具栏提供 API 密钥配置和环境检查。

在 PowerShell 中进入本目录运行命令。当前机器已安装项目专用 uv、Python 3.12、Pandoc 和用户级 MiKTeX。

```powershell
cd D:\pdf_converter\factory
Copy-Item .env.example .env
# 用本地编辑器在 .env 填写密钥。
.\.venv\Scripts\pdf-factory doctor
.\.venv\Scripts\pdf-factory import .\input\factory-20-synthetic.pdf
.\.venv\Scripts\pdf-factory run <book_id>
```

首次配置时复制模板。已有 .env 时直接编辑。省略 import 文件参数会扫描本目录 input 下的 PDF。book_id 为导入时输出的完整 SHA-256。输出位于 output 下以 book_id 命名的目录。重新部署可使用 `uv sync --locked --python 3.12`，并安装支持 xeCJK 的 XeLaTeX 和宋体。

| 命令 | 用途 |
|---|---|
| prepare | 本地生成分块、原始页图及增强页图 |
| run / resume | 校验源文件摘要，确认后调用 OCR 和图文校对，齐页后生成原版式清晰版 |
| review / report | 显示异常及其原页，生成 HTML 报告 |
| export | 使用已有 OCR 和校对结果生成 `book_clear.pdf`。加 `--reflow` 可生成 A4 流式版 `book_reflow.pdf` |
| searchable | 使用旧转换器环境中的本地 RapidOCR，在源页面副本上添加隐形文本 |
| mineru | 用独立安装的 MinerU 4.1 基础包运行 basic tier，另存 mineru.md |

上表命令均接 book_id。API 结果保存在 raw_ocr；逐页原文、规范化结果及重试版本保存在 pages。proofreading 包含视觉校对原始响应和结构化结果。高置信度且原文唯一匹配的正文与公式勘误进入 Markdown。逻辑疑点和电路连接进入报告。插图从原始渲染裁剪，原图与增强图分别保存。

默认 PDF 以原页为底本。对可单独替换的整页扫描图按原像素尺寸提亮纸底、增强墨迹及锐化，在图表区采用较温和的处理。图片、印刷页码、公式和正文沿用原坐标，页面尺寸和方向保留。其他页面沿用来源图层。搜索、选取和复制使用按 OCR 区域放置的隐形文字层。校对修订进入文字层和 Markdown。流式版用 XeLaTeX 重新排版，页数和图文位置会随内容变化。

断线时使用 review 查看 unknown 分块，核对服务端情况后，使用 `resume <book_id> --retry-job <分块编号>` 显式重新提交。重复提交可能再次计费。SQLite 与 raw_ocr 需一起保留。无异常的成功分块在重启时直接复用。

`tests/sample_book.py` 生成 20 页合成扫描样本，五种页面内容各四页。运行离线回归：

```powershell
.\.venv\Scripts\python -m unittest discover -s tests -v
```

真实教材验收按 20、100、500 页顺序进行。每轮保留输入摘要、质量报告、图像和公式的抽查结果。真实云端验收需要在本机配置账号并明确确认上传。
