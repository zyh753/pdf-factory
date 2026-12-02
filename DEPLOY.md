# 在 Windows 部署 PDF Factory

## Windows EXE 安装器

从 [GitHub Releases](https://github.com/zyh753/pdf-factory/releases) 下载 `PDF-Factory-*-Windows-x64-Setup.exe` 并双击。安装后从开始菜单打开 PDF Factory，首次启动会联网配置 Python 3.12 和本地 OCR。若需要 MinerU 或 XeLaTeX，可在 PDF Factory 的开始菜单文件夹中运行「Install MinerU and XeLaTeX」。

安装版默认将教材任务、输入和输出保存在 `%LOCALAPPDATA%\PDF Factory`。使用 DeepSeek 时可通过 GUI 保存本机的 API 密钥。

## ZIP 或源码部署

1. 将部署 ZIP 或 GitHub 源码 ZIP 解压到可写目录，例如 `D:\PDF-Factory`。
2. 双击 `Start_GUI.cmd`。首次启动需要联网安装 Python 3.12、RapidOCR、MinerU 4.1 基础包及所需的 XeLaTeX。安装完成后自动打开界面，后续双击同一个文件即可。
3. 如需检查依赖或使用 DeepSeek，在界面中打开「环境和 API 检查」或「配置 API 密钥」。每台设备单独配置密钥。

支持 Windows 10/11 x64。部署 ZIP 自带 uv，源码版会在首次启动时安装 uv。已找到 XeLaTeX 时会复用，否则为当前 Windows 用户安装 MiKTeX。首次使用 OCR、MinerU 或 XeLaTeX 时可能另需联网下载模型或宏包。

原版搜索化和 MinerU 解析在本机处理 PDF。原版搜索化尝试使用 DirectML，优先选择 NVIDIA 显卡，初始化失败时使用 CPU。原位重建可以使用已有的 DeepSeek 识别和校对结果。

重建 PDF 使用宋体、黑体和 Cambria。若缺少 SimSun 或 SimHei，可在 Windows 中安装简体中文补充字体。

CLI 入口位于项目内的 `.venv\Scripts\pdf-factory.exe`。GUI 和 CLI 共用 `input` 和 `output`。迁移已有任务时复制 `output`，并确保新设备能访问任务清单中记录的原始 PDF 路径。

若安装中断，可重新运行 `Start_GUI.cmd` 或 `Install.cmd`。更新源码后可运行一次 `Install.cmd` 同步依赖。
