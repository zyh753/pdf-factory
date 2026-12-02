# PDF Factory 0.2.0 Windows x64 部署

1. 将整个 ZIP 解压到可写的目录，例如 D:\PDF-Factory。保留解压后的目录结构。
2. 双击 Install.cmd。首次运行需要联网下载 Python 3.12、锁定的 Python 依赖和 MinerU 4.1 基础包。缺少 XeLaTeX 时安装当前用户的 MiKTeX。首次使用 MinerU 或 XeLaTeX 还可能下载模型或宏包。
3. 双击 Start_GUI.cmd。先点「环境和 API 检查」。使用云端功能时，在「配置 API 密钥」中填入本设备的密钥。

程序支持 Windows 10/11 x64。安装包自带 uv。RapidOCR 使用包自带的 PP-OCRv3 模型，可在 CPU 上运行。可选的独立显卡和推理工具由各自运行时识别。运行原版搜索化或 MinerU 本地解析时，教材在本机处理。原位重建可以复用已有的 DeepSeek 识别和校对文件。

重建 PDF 使用宋体、黑体和 Cambria。如果设备没有 SimSun 或 SimHei，请先在 Windows 安装简体中文补充字体。

命令行在 factory 目录运行 .venv\Scripts\pdf-factory.exe。任务、输入和输出分别存放在 factory\input 和 factory\output 中，GUI 和 CLI 共用这些文件。迁移已有任务时复制对应的输出子目录，确保新设备能访问任务清单中记录的原始 PDF 路径。API 密钥在每台设备上单独配置。

若设备阻止脚本或自动安装，按需从官方下载安装 XeLaTeX，并在 PDF Factory 环境检查中确认路径。 [MiKTeX 官方下载](https://miktex.org/download)
