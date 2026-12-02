"""Windows desktop front end for the PDF Factory commands."""
import ctypes
import json
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from dotenv import dotenv_values, set_key

from .jobs import UPLOAD_PROMPT


PRODUCTS = {
    "原位重建（整本 20 页）": "rebuild_20.pdf",
    "原位重建（指定页）": "rebuild_pilot.pdf",
    "原版式清晰 PDF": "book_clear.pdf",
    "原版式 PDF": "book_layout.pdf",
    "原版可搜索 PDF": "book_searchable.pdf",
    "A4 流式版 PDF": "book_reflow.pdf",
    "质量报告": "quality_report.html",
    "重建逐页测试报告": "rebuild_20_report.html",
    "可编辑 Markdown": "book.md",
    "MinerU Markdown": "mineru.md",
    "任务清单": "manifest.json",
}


def pages_from_entry(value, count):
    if not value.strip():
        return list(range(1, count + 1))
    seen = {}
    for part in re.split(r"[,，]", value.strip()):
        match = re.fullmatch(r"\s*([0-9]+)(?:\s*-\s*([0-9]+))?\s*", part)
        if not match:
            raise ValueError("页码请填写 1,3-5 这样的格式。")
        first = int(match[1])
        last = int(match[2] or match[1])
        if not 1 <= first <= last <= count:
            raise ValueError(f"来源页码范围为 1–{count}。")
        for number in range(first, last + 1):
            seen[number] = None
    return list(seen)


def retry_arguments(value):
    if not value.strip():
        return []
    numbers = re.split(r"[\s,，]+", value.strip())
    if any(not re.fullmatch(r"[1-9][0-9]*", number) for number in numbers):
        raise ValueError("请填写正整数分块编号，例如 2,5。")
    return [item for number in dict.fromkeys(numbers) for item in ("--retry-job", number)]


def execution_status(folder, count):
    ready = sum(1 for _ in (folder / "pages").glob("p*.json"))
    reviewed = sum(1 for _ in (folder / "proofreading").glob("p*.json"))
    return (f"OCR {ready} · 校对 {reviewed}" if ready or reviewed else
            "已预处理" if (folder / "chunks.json").is_file() else "已导入")


class FactoryApp:
    def __init__(self, root, workspace):
        self.root = root
        self.workspace = workspace
        self.events = queue.Queue()
        self.busy = False
        self.books = {}
        self.actions = []
        self.last_import = None
        self.status = tk.StringVar(value="就绪")
        self.detail = tk.StringVar(value="请选择一个教材任务")
        self.product = tk.StringVar()
        self.pages = tk.StringVar()
        self.retry = tk.StringVar()
        root.title("PDF Factory · 教材数字化")
        root.geometry("1120x760")
        root.minsize(890, 650)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.build()
        self.refresh()
        self.poll_job = root.after(80, self.poll)

    def button(self, parent, text, command, **pack):
        element = ttk.Button(parent, text=text, command=command)
        element.pack(side="left", padx=(0, 7), **pack)
        self.actions.append(element)
        return element

    def build(self):
        app = ttk.Frame(self.root, padding=16)
        app.pack(fill="both", expand=True)
        caption = ttk.Frame(app)
        caption.pack(fill="x", pady=(0, 10))
        ttk.Label(caption, text="PDF Factory", font=("Microsoft YaHei UI", 17, "bold")).pack(side="left")
        ttk.Label(caption, text="教材数字化", padding=(12, 0)).pack(side="left")

        toolbar = ttk.Frame(app)
        toolbar.pack(fill="x", pady=(0, 10))
        self.button(toolbar, "导入 PDF…", self.select_pdfs)
        self.button(toolbar, "扫描 input 文件夹", lambda: self.start([["import"]], "批量导入"))
        self.button(toolbar, "环境和 API 检查", lambda: self.start([["doctor"]], "环境检查"))
        self.button(toolbar, "配置 API 密钥…", self.configure_key)
        self.button(toolbar, "刷新任务", self.refresh)

        grid = ttk.Panedwindow(app, orient="horizontal")
        grid.pack(fill="both", expand=True)
        left = ttk.Frame(grid)
        right = ttk.Frame(grid, padding=(14, 0, 0, 0))
        grid.add(left, weight=1)
        grid.add(right, weight=2)
        self.tree = ttk.Treeview(left, columns=("pages", "state"), selectmode="browse")
        self.tree.heading("#0", text="教材任务")
        self.tree.heading("pages", text="页数")
        self.tree.heading("state", text="状态")
        self.tree.column("#0", minwidth=160, width=208)
        self.tree.column("pages", minwidth=38, width=42, stretch=False, anchor="center")
        self.tree.column("state", minwidth=120, width=135)
        scroll = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.update_selection)

        ttk.Label(right, textvariable=self.detail, wraplength=620, justify="left").pack(fill="x", pady=(0, 8))
        tabs = ttk.Notebook(right)
        tabs.pack(fill="both", expand=True)
        for title, builder in (("识别与校对", self.processing_tab),
                               ("排版与导出", self.export_tab), ("复核与文件", self.review_tab)):
            panel = ttk.Frame(tabs, padding=12)
            tabs.add(panel, text=title)
            builder(panel)

        log_frame = ttk.LabelFrame(app, text="处理日志", padding=6)
        log_frame.pack(fill="both", pady=(12, 6))
        log_scroll = ttk.Scrollbar(log_frame, orient="vertical")
        self.log = tk.Text(log_frame, height=10, wrap="word", state="disabled",
                           relief="flat", yscrollcommand=log_scroll.set, font=("Microsoft YaHei UI", 9))
        log_scroll.configure(command=self.log.yview)
        log_scroll.pack(side="right", fill="y")
        self.log.pack(side="left", expand=True, fill="both")
        footer = ttk.Frame(app)
        footer.pack(fill="x")
        self.progress = ttk.Progressbar(footer, mode="indeterminate", length=108)
        self.progress.pack(side="left", padx=(0, 7))
        ttk.Label(footer, textvariable=self.status).pack(side="left")

    def processing_tab(self, panel):
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=(0, 8))
        self.button(row, "本地预处理", lambda: self.for_book("prepare", "本地预处理"))
        self.button(row, "原版搜索化", lambda: self.for_book("searchable", "RapidOCR 原版搜索化"))
        self.button(row, "MinerU 本地解析", lambda: self.for_book("mineru", "MinerU 本地解析"))
        ttk.Label(panel, text="RapidOCR 保留扫描页并添加文字层。MinerU 导出 Markdown。", wraplength=550).pack(anchor="w")
        ttk.Separator(panel).pack(fill="x", pady=12)
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=(0, 8))
        self.button(row, "DeepSeek OCR 与校对", lambda: self.for_book("run", "云端 OCR 与校对"))
        self.button(row, "继续云端任务", self.resume)
        fields = ttk.Frame(panel)
        fields.pack(fill="x")
        ttk.Label(fields, text="重试分块编号").pack(side="left")
        ttk.Entry(fields, textvariable=self.retry, width=13).pack(side="left", padx=7)
        ttk.Label(fields, text="留空继续普通任务").pack(side="left")

    def export_tab(self, panel):
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=(0, 10))
        ttk.Label(row, text="来源 PDF 页码").pack(side="left")
        ttk.Entry(row, textvariable=self.pages, width=17).pack(side="left", padx=7)
        ttk.Label(row, text="留空为整本，如 1,3-5").pack(side="left")
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=(0, 10))
        self.button(row, "原位重建 PDF", self.rebuild)
        self.button(row, "原版式清晰 PDF", lambda: self.for_book("export", "原版式清晰 PDF"))
        self.button(row, "A4 流式 PDF", lambda: self.for_book("export", "A4 流式 PDF", "--reflow"))
        ttk.Label(panel, text="原位重建复用已保存的 OCR 与校对结果，按原页位置重排正文、公式和图片。",
                  wraplength=535).pack(anchor="w")

    def review_tab(self, panel):
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=(0, 12))
        self.button(row, "查看异常页", lambda: self.for_book("review", "检查异常页"))
        self.button(row, "生成质量报告", lambda: self.for_book("report", "生成质量报告"))
        self.button(row, "打开输出文件夹", lambda: self.open_file(folder=True))
        row = ttk.Frame(panel)
        row.pack(fill="x")
        self.products = ttk.Combobox(row, textvariable=self.product, state="readonly", width=28)
        self.products.pack(side="left", padx=(0, 7))
        self.button(row, "打开文件", self.open_file)

    def refresh(self):
        selected = self.last_import or self.selected()
        self.last_import = None
        self.tree.delete(*self.tree.get_children())
        self.books.clear()
        for path in sorted((self.workspace / "output").glob("*/manifest.json"), key=lambda path: path.stat().st_mtime,
                           reverse=True):
            try:
                manifest = json.loads(path.read_bytes())
                book = manifest["book_id"]
                if book != path.parent.name or not re.fullmatch("[0-9a-f]{64}", book):
                    continue
                count = int(manifest["page_count"])
                self.books[book] = manifest
                filename = manifest["filename"]
                label = filename if len(filename) <= 22 else filename[:9] + "…" + filename[-11:]
                self.tree.insert("", "end", iid=book, text=label,
                                 values=(count, execution_status(path.parent, count)))
            except (OSError, ValueError, KeyError, TypeError):
                continue
        if selected in self.books:
            self.tree.selection_set(selected)
            self.tree.see(selected)
        elif self.books:
            self.tree.selection_set(next(iter(self.books)))
        self.update_selection()

    def selected(self):
        return next(iter(self.tree.selection()), None)

    def update_selection(self, _event=None):
        book = self.selected()
        current = self.books.get(book)
        labels = []
        if current:
            self.detail.set(f'{current["filename"]}\n{current["page_count"]} 页 · {current["size_bytes"]:,} 字节')
            folder = self.workspace / "output" / book
            labels = [label for label, name in PRODUCTS.items() if (folder / name).is_file()]
        else:
            self.detail.set("请选择一个教材任务")
        self.products.configure(values=labels)
        if self.product.get() not in labels:
            self.product.set(next(iter(labels), ""))

    def selected_or_alert(self):
        book = self.selected()
        if not book:
            messagebox.showinfo("PDF Factory", "请先导入或选择教材。", parent=self.root)
        return book

    def select_pdfs(self):
        names = filedialog.askopenfilenames(parent=self.root, title="选择一个或多个教材 PDF",
                                           filetypes=[("PDF", "*.pdf")])
        if names:
            self.start([["import", name] for name in names], "导入教材")

    def for_book(self, command, title, *options):
        book = self.selected_or_alert()
        if book:
            self.start([[command, book, *options]], title)

    def resume(self):
        try:
            options = retry_arguments(self.retry.get())
        except ValueError as error:
            messagebox.showerror("分块编号", str(error), parent=self.root)
            return
        self.for_book("resume", "继续云端任务", *options)

    def rebuild(self):
        book = self.selected_or_alert()
        if not book:
            return
        try:
            pages = pages_from_entry(self.pages.get(), self.books[book]["page_count"])
        except ValueError as error:
            messagebox.showerror("来源页码", str(error), parent=self.root)
            return
        folder = self.workspace / "output" / book
        steps = [] if (folder / "book_searchable.pdf").exists() else [["searchable", book]]
        steps.append(["rebuild-pilot", book, "--pages", *map(str, pages)])
        self.start(steps, "原位重建 PDF")

    def configure_key(self):
        path = self.workspace / ".env"
        previous = dotenv_values(path)
        prompt = "已配置密钥。输入新密钥可替换。" if previous.get("DEEPSEEK_API_KEY") else "输入 DeepSeek API 密钥。"
        key = simpledialog.askstring("DeepSeek API 密钥", prompt, parent=self.root, show="•")
        if not key or not key.strip():
            return
        key = key.strip()
        if not key.isascii() or any(c.isspace() for c in key):
            messagebox.showerror("密钥格式", "请粘贴完整密钥。密钥中不能有空格或换行。", parent=self.root)
            return
        try:
            for name, value in dotenv_values(self.workspace / ".env.example").items():
                if name != "DEEPSEEK_API_KEY" and value and not previous.get(name):
                    set_key(path, name, value)
            set_key(path, "DEEPSEEK_API_KEY", key)
            self.status.set("密钥已保存")
        except OSError:
            messagebox.showerror("设置", "无法保存项目的 .env 配置。", parent=self.root)

    def open_file(self, folder=False):
        book = self.selected_or_alert()
        if not book:
            return
        root = self.workspace / "output" / book
        filename = PRODUCTS.get(self.product.get())
        if not folder and not filename:
            messagebox.showinfo("输出", "请选择已生成的文件。", parent=self.root)
            return
        try:
            os.startfile(root if folder else root / filename)
        except OSError:
            messagebox.showerror("输出", "无法打开选中的文件。", parent=self.root)

    def start(self, commands, title):
        if self.busy:
            return
        self.busy = True
        self.status.set(f"正在{title}")
        self.progress.start(12)
        for button in self.actions:
            button.state(["disabled"])
        threading.Thread(target=self.worker, args=(commands, title), daemon=True).start()

    def worker(self, commands, title):
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        python = Path(sys.executable).with_name("python.exe")
        code = 1
        declined = False
        try:
            for arguments in commands:
                command = arguments[0]
                self.events.put(("log", f"\n› {command}\n"))
                before_prompt = []
                with subprocess.Popen([str(python), "-u", "-m", "pdf_factory.cli", *arguments],
                                      cwd=self.workspace, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, encoding="utf8", errors="replace",
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
                    for line in process.stdout:
                        self.events.put(("log", line))
                        stripped = line.strip()
                        if command == "import" and re.fullmatch("[0-9a-f]{64}", stripped):
                            self.events.put(("imported", stripped))
                        elif command in {"run", "resume"} and stripped == UPLOAD_PROMPT:
                            reply = queue.Queue(maxsize=1)
                            self.events.put(("confirm", "".join(before_prompt), reply))
                            accepted = reply.get()
                            declined = not accepted
                            process.stdin.write("y\n" if accepted else "n\n")
                            process.stdin.flush()
                        else:
                            before_prompt.append(line)
                    code = process.wait()
                if code:
                    break
        except OSError as error:
            self.events.put(("log", f"{error}\n"))
            code = 1
        self.events.put(("done", title, code, declined))

    def poll(self):
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            kind, *values = event
            if kind == "log":
                self.log.configure(state="normal")
                self.log.insert("end", values[0])
                self.log.see("end")
                self.log.configure(state="disabled")
            elif kind == "imported":
                self.last_import = values[0]
            elif kind == "confirm":
                details, reply = values
                self.confirm_upload(details, reply)
            elif kind == "done":
                title, code, declined = values
                self.busy = False
                self.progress.stop()
                self.status.set(f"{title}完成" if code == 0 else "已取消上传" if declined else f"{title}未完成，请查看日志")
                for button in self.actions:
                    button.state(["!disabled"])
                self.refresh()
        self.poll_job = self.root.after(80, self.poll)

    def confirm_upload(self, details, reply):
        dialog = tk.Toplevel(self.root)
        dialog.title("确认上传到 DeepSeek")
        dialog.transient(self.root)
        dialog.geometry("630x365")
        dialog.grab_set()
        pane = ttk.Frame(dialog, padding=12)
        pane.pack(fill="both", expand=True)
        ttk.Label(pane, text="本轮上传范围与预计费用").pack(anchor="w")
        body = ttk.Frame(pane)
        body.pack(fill="both", expand=True, pady=8)
        scroll = ttk.Scrollbar(body, orient="vertical")
        box = tk.Text(body, height=11, wrap="word", yscrollcommand=scroll.set)
        scroll.configure(command=box.yview)
        scroll.pack(side="right", fill="y")
        box.insert("1.0", details)
        box.configure(state="disabled")
        box.pack(side="left", fill="both", expand=True)
        choices = ttk.Frame(pane)
        choices.pack(fill="x")

        def respond(accepted):
            reply.put(accepted)
            dialog.destroy()

        yes = ttk.Button(choices, text="同意上传", command=lambda: respond(True))
        no = ttk.Button(choices, text="取消", command=lambda: respond(False))
        no.pack(side="right")
        yes.pack(side="right", padx=8)
        no.focus_set()
        dialog.protocol("WM_DELETE_WINDOW", lambda: respond(False))
        dialog.bind("<Escape>", lambda _event: respond(False))

    def close(self):
        if self.busy:
            messagebox.showinfo("正在处理", "当前操作仍在运行。完成后即可关闭窗口。", parent=self.root)
        else:
            self.root.after_cancel(self.poll_job)
            self.root.destroy()


def main():
    if os.name == "nt":
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    root = tk.Tk()
    FactoryApp(root, Path(__file__).absolute().parents[2])
    root.mainloop()


if __name__ == "__main__":
    main()
