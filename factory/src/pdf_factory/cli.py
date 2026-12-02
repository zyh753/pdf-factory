import argparse
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import httpx
from dotenv import dotenv_values

from .book import import_book, prepare
from .jobs import export, load, report, run


def doctor():
    config = dotenv_values(Path(".env"))
    print("Python", sys.version.split()[0], "| SQLite", sqlite3.sqlite_version)
    for name in ("pymupdf", "pillow", "opencv-python", "httpx", "rapidocr-onnxruntime"):
        try:
            print(name, version(name))
        except PackageNotFoundError:
            print(name, "未安装")
    for command in ("pandoc", "xelatex", "mineru"):
        found = shutil.which(command)
        if command == "pandoc" and not found:
            import pypandoc
            found = pypandoc.get_pandoc_path()
        print(command, found or "未找到")
    key = config.get("DEEPSEEK_API_KEY")
    if not key:
        print("未配置 .env API Key，跳过账户连接测试。")
        return 0
    base = (config.get("DEEPSEEK_BASE_URL") or "").rstrip("/")
    if base != "https://api.deepseek.com":
        print("请配置 DeepSeek 官方 API 地址。")
        return 1
    try:
        response = httpx.get(base + "/models", headers={"Authorization": f"Bearer {key}"}, timeout=15)
        response.raise_for_status()
        models = [item["id"] for item in response.json()["data"]]
        if config.get("DEEPSEEK_REVIEW_MODEL") not in models:
            print("账户模型列表未包含配置的校对模型。")
            return 1
    except httpx.HTTPStatusError as error:
        print("模型列表检查失败 HTTP", error.response.status_code)
        return 1
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as error:
        print("模型列表检查失败", type(error).__name__)
        return 1
    print("API 已连接，账户可用模型包含配置的校对模型。")
    return 0


def main():
    local_tools = Path(__file__).absolute().parents[2] / ".tools/bin"
    os.environ["PATH"] += os.pathsep + str(local_tools)
    miktex = Path(os.getenv("LOCALAPPDATA", ".")) / "Programs/MiKTeX/miktex/bin/x64"
    if not shutil.which("xelatex") and (miktex / "xelatex.exe").exists():
        os.environ["PATH"] += os.pathsep + str(miktex)
    parser = argparse.ArgumentParser(prog="pdf-factory")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor")
    commands.add_parser("import").add_argument("pdf", nargs="?", type=Path)
    trial = commands.add_parser("rebuild-pilot", help="使用已有识别结果试排指定来源页")
    trial.add_argument("book_id")
    trial.add_argument("--pages", nargs="+", required=True, type=int)
    for name in ("prepare", "run", "resume", "review", "export", "report", "mineru", "searchable"):
        command = commands.add_parser(name)
        command.add_argument("book_id")
        if name == "resume":
            command.add_argument("--retry-job", action="append", type=int, default=[])
        if name == "export":
            command.add_argument("--reflow", action="store_true", help="生成 A4 流式排版版")
    args = parser.parse_args()
    if args.command == "doctor":
        return doctor()
    if args.command == "import":
        files = [args.pdf] if args.pdf else sorted(Path("input").glob("*.pdf"))
        if not files:
            parser.error("input 目录中没有 PDF")
        for file in files:
            print(import_book(file).name)
        return 0
    if not re.fullmatch("[0-9a-f]{64}", args.book_id):
        parser.error("book_id 应为导入时显示的 SHA-256")
    folder = Path("output") / args.book_id
    if not (folder / "manifest.json").is_file():
        parser.error("找不到教材任务")
    try:
        if args.command == "prepare":
            prepare(folder)
        elif args.command in ("run","resume"):
            try:
                return run(folder, getattr(args,"retry_job",[]))
            finally:
                report(folder)
        elif args.command in ("review","report"):
            issues = report(folder)
            if args.command == "review":
                print("\n".join(issues) or "没有待复核记录")
            print(folder / "quality_report.html")
        elif args.command == "export":
            print(export(folder, reflow=args.reflow))
        elif args.command == "rebuild-pilot":
            from .rebuild import pilot

            print(pilot(folder, args.pages))
        else:
            source = load(folder / "manifest.json")["source"]
            if args.command == "mineru":
                subprocess.run(["mineru-kit","parse",source,"-o",str(folder/"mineru.md"),
                                "--tier","basic"],check=True)
            else:
                repo = Path(__file__).absolute().parents[3]
                print("原版搜索化使用本地 RapidOCR / PP-OCR，在源页面副本叠加隐形文字层。")
                legacy = repo / ".venv/Scripts/python.exe"
                python = legacy if legacy.is_file() else sys.executable
                subprocess.run([str(python),str(repo/"factory/local_search.py"),
                                source,str((folder/"book_searchable.pdf").absolute())],
                               cwd=repo,check=True)
    except (OSError, ValueError, KeyError, EOFError, sqlite3.Error, subprocess.SubprocessError, httpx.HTTPError) as exc:
        parser.exit(1, f"处理未完成：{exc}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
