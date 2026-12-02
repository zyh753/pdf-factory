# PDF Factory 安装与阶段验收

2026-12-02 在 D 盘工作区实测 Windows 11 x64 build 26200，可用物理内存总量 31.36 GiB，RTX 5060 Laptop 显存 8151 MiB，驱动 610.47。D 盘剩余约 1.36 TiB。宋体字体文件存在。原项目使用 Python 3.13.7，其 8 项单元测试通过。命令路径中未检出 uv、Python 3.12、Pandoc 和 XeLaTeX。

1. 在 factory 子目录单独安装 uv 和 Python 3.12，创建独立虚拟环境。基础依赖使用 PyMuPDF、opencv-python-headless、Pillow、httpx 和 python-dotenv。sqlite3 使用标准库。用 uv 锁定版本，验证 CLI 入口、依赖导入与 SQLite 写入。
2. 逐页检测文本层、记录页尺寸和 SHA-256，验证混合 PDF、分块边界及 300 DPI 渲染。已有 output 目录存放上一个转换器的结果，输入教材应放到独立的 input 目录。
3. OCR 先用本地响应样本测试页码、截断、缺页、重复页、HTTP 200 携带 error 和断线。上传前按实际分块显示来源文件、页数、大小和预估费用。官方以成功识别页数计费，当前为每千页 0.225 美元。
4. 校对使用配置中的 Flash 模型，先用固定响应验证四类校对记录、视觉输入及不确定连接的保留，再验证真实模型输出。
5. 安装 Pandoc 及带 XeLaTeX、xeCJK、中文字体支持的 TeX 发行版。以同时包含中文、公式、宽表格和电路图的最小文档验证编译、文本提取和渲染。MinerU 4.1 基础包单独验证可用版本、CLI 和本地解析能力，再决定是否增加推理依赖。
6. 通过 SQLite 中断恢复测试后，按 20、100、500 页逐级验收。20 页样本须包含正文、公式、表格、数字逻辑图和 MOS 电路图。每一级均检查源文件摘要、页码、原图、异常记录及最终 PDF。

官方资料：[OCR](https://api-docs.deepseek.com/guides/ocr/)、[视觉输入](https://api-docs.deepseek.com/guides/vision/)、[计价](https://api-docs.deepseek.com/quick_start/pricing/)、[MinerU](https://github.com/opendatalab/MinerU)、[Pandoc](https://pandoc.org/installing.html)。
