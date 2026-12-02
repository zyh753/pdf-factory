import html
import json
import msvcrt
import sqlite3
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from decimal import Decimal
from pathlib import Path

import httpx
import pymupdf
from dotenv import dotenv_values

from .book import digest, prepare, save_json, write
from .export import corrected_text, export
from .ocr import ServiceError, normalize, recognize
from .review import review_page


UPLOAD_PROMPT = "允许上传上述教材分块及待校对原页图像？[y/N]"

SCHEMA = """CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY, first INTEGER, last INTEGER, file TEXT,
    state TEXT DEFAULT 'pending', attempts INTEGER DEFAULT 0, detail TEXT DEFAULT '')"""


def load(path):
    return json.loads(path.read_bytes())


@contextmanager
def database(folder):
    with closing(sqlite3.connect(folder / "jobs.sqlite", timeout=30)) as db:
        db.row_factory = sqlite3.Row
        with db:
            db.execute(SCHEMA)
            yield db


@contextmanager
def exclusive(folder):
    with (folder / ".run.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def status(folder, job, state, detail=""):
    with database(folder) as db:
        db.execute("UPDATE jobs SET state=?,detail=? WHERE id=?", (state, detail, job))


def split(folder, job, ranges):
    with pymupdf.open(folder / job["file"]) as parent, database(folder) as db:
        for first, last in ranges:
            name = f"chunks/retry-{job['id']}-{first}-{last}.pdf"
            with pymupdf.open() as child:
                child.insert_pdf(parent, from_page=first-job["first"], to_page=last-job["first"])
                write(folder / name, child.tobytes(garbage=4, deflate=True))
            db.execute("INSERT INTO jobs(first,last,file) VALUES(?,?,?)", (first,last,name))
        db.execute("UPDATE jobs SET state='split' WHERE id=?", (job["id"],))


def accept(folder, job, result):
    retry = []
    issues = []
    for row in normalize(result, job["first"], job["last"]):
        number = row["source_page"]
        name = f"p{number:05}.json"
        save_json(folder / "pages/versions" / f"{job['id']}-{job['attempts']}" / name, row)
        save_json(folder / "pages" / name, row)
        if row["ocr_status"] in ("length", "empty") and job["first"] != job["last"]:
            retry.append((number, number))
        elif row["ocr_status"] != "stop":
            issues.append(f"{number} {row['ocr_status']}")
    if (job["first"] == job["last"] and job["attempts"] == 1 and
            not job["file"].startswith("chunks/retry-") and row["ocr_status"] in ("length", "empty")):
        status(folder, job["id"], "pending", f"单页 OCR {row['ocr_status']}，重试一次")
    elif retry:
        split(folder, job, retry)
    else:
        status(folder, job["id"], "review" if issues else "done", ", ".join(issues))


def process(folder, job, client):
    jid = job["id"]
    with database(folder) as db:
        db.execute("UPDATE jobs SET state='sending', attempts=attempts+1 WHERE id=?", (jid,))
        job = db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    raw = folder / "raw_ocr" / f"{jid}-{job['attempts']}.json"
    try:
        result = recognize(client, folder / job["file"], raw)
        accept(folder, job, result)
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if code in (413, 504) and job["first"] < job["last"]:
            mid = (job["first"] + job["last"]) // 2
            split(folder, job, [(job["first"], mid), (mid+1, job["last"])])
        elif code in (429, 503) and job["attempts"] < 3:
            time.sleep(2**job["attempts"])
            status(folder, jid, "pending", str(code))
        else:
            hints = {400:"检查参数和文件", 402:"余额不足", 408:"检查上传速度",
                     413:"单页过大",504:"单页超时"}
            status(folder, jid, "error", f"{code} {hints.get(code, '请检查服务状态')}")
    except httpx.RequestError:
        status(folder, jid, "unknown", "连接中断，服务端可能已计费")
    except ServiceError as exc:
        codes = {exc.code, exc.kind}
        if "gateway_timeout_error" in codes and job["first"] < job["last"]:
            mid = (job["first"] + job["last"]) // 2
            split(folder, job, [(job["first"], mid), (mid+1, job["last"])])
        elif codes.intersection({"service_unavailable","internal_error","server_error"}) and job["attempts"] < 3:
            time.sleep(2**job["attempts"])
            status(folder, jid, "pending", "服务端暂时不可用")
        else:
            status(folder, jid, "error", f"详见 {raw.name}")
    except (ValueError, KeyError, TypeError) as exc:
        status(folder, jid, "review", f"请检查原始响应 {raw.name} ({type(exc).__name__})")


def report(folder):
    manifest = load(folder / "manifest.json")
    with database(folder) as db:
        jobs = db.execute("SELECT * FROM jobs ORDER BY id").fetchall()
    issues = []
    sections = []
    for job in jobs:
        if job["state"] not in ("done", "split"):
            issues.append(f"分块 {job['id']}（原页 {job['first']}–{job['last']}） {job['state']} {job['detail']}")
    for page in range(1, manifest["page_count"] + 1):
        name = f"p{page:05}.json"
        source = folder / "pages" / name
        geometry = folder / "geometry" / name
        if geometry.exists() and load(geometry)["possible_sideways_text"]:
            issues.append(f"原页 {page} 疑似侧向文字，请核对阅读方向")
        proof = folder / "proofreading" / name
        if not source.exists() or load(source)["ocr_status"] != "stop":
            issues.append(f"原页 {page} OCR {load(source)['ocr_status'] if source.exists() else '待处理'}")
        elif not proof.exists():
            issues.append(f"原页 {page} 待校对")
        else:
            reviewed = load(proof)
            _, applied = corrected_text(load(source), reviewed)
            entries = []
            for task, changes in reviewed["tasks"].items():
                for change in changes:
                    needs_review = (task in ("logic","circuit") or change.get("uncertain")
                                    or (change["original"] != change["revised"] and change not in applied))
                    if needs_review:
                        issues.append(f"原页 {page} {task} {json.dumps(change,ensure_ascii=False)}")
                    state = "已采纳" if change in applied else "待复核" if needs_review else "保留原文"
                    entries.append(f"<details><summary>{state} · {html.escape(task)} · "
                                   f"{html.escape(str(change['reason']))}</summary><pre>"
                                   f"{html.escape(json.dumps(change,ensure_ascii=False,indent=2))}</pre></details>")
            sections.append(f'<section><h2>来源 PDF 第 {page} 页</h2><a href="assets/original/p{page:05}.png">原页图像</a>'
                            f' · <a href="proofreading/{name}">校对 JSON</a> · 采纳 {len(applied)} 处'
                            + "".join(entries) + "</section>")
    body = "".join(f"<li>{html.escape(x)}</li>" for x in issues if "{" not in x)
    title = html.escape(manifest["filename"])
    write(folder / "quality_report.html", (f'<!doctype html><meta charset="utf-8"><title>质量报告</title>'
          '<style>body{font:16px/1.6 "Microsoft YaHei",sans-serif;max-width:60rem;margin:3rem auto;padding:0 1rem}'
          'section{border-top:1px solid #bbb}details{margin:.6em 0}summary{cursor:pointer}pre{white-space:pre-wrap}</style>'
          f'<h1>{title}</h1><p>来源 PDF 共 {manifest["page_count"]} 页 · 已校对 {len(sections)} 页 · 待处理或复核记录 {len(issues)}</p>'
          f'<ul>{body}</ul>{"".join(sections)}').encode("utf8"))
    return issues


def run(folder, retry_jobs):
    manifest = load(folder / "manifest.json")
    if digest(Path(manifest["source"])) != manifest["sha256"]:
        raise ValueError("源文件摘要不匹配")
    config = dotenv_values(".env")
    settings = tomllib.loads(Path(__file__).with_name("settings.toml").read_text("utf8"))["deepseek"]
    with exclusive(folder):
        parts = load(folder / "chunks.json") if (folder / "chunks.json").exists() else prepare(folder)
        with database(folder) as db:
            if not db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]:
                db.executemany("INSERT INTO jobs(first,last,file) VALUES(:first,:last,:file)", parts)
            interrupted = db.execute("SELECT * FROM jobs WHERE state='sending'").fetchall()
        for job in interrupted:
            raw = folder / "raw_ocr" / f"{job['id']}-{job['attempts']}.json"
            try:
                result = load(raw)
                if "pages" not in result:
                    raise ValueError
                accept(folder, job, result)
            except (ValueError, OSError, KeyError, TypeError):
                status(folder, job["id"], "unknown", "上次提交中断，请核对后明确重试")
        with database(folder) as db:
            for jid in retry_jobs:
                db.execute("UPDATE jobs SET state='pending' WHERE id=? AND state IN ('unknown','error','review') AND attempts<3", (jid,))
            pending = db.execute("SELECT * FROM jobs WHERE state='pending'").fetchall()
        pages = sum(j["last"]-j["first"]+1 for j in pending)
        count = manifest["page_count"]
        proof_due = any(not (folder / "proofreading" / p.name).exists() and load(p)["ocr_status"]=="stop"
                        for p in (folder/"pages").glob("p*.json"))
        if pending or proof_due:
            cost = Decimal(settings["ocr_usd_per_thousand_pages"])*pages/1000
            print(f"{manifest['filename']} | {count} 页 | {manifest['size_bytes']} 字节")
            for j in pending:
                print(f"原页 {j['first']}–{j['last']} | {(folder/j['file']).stat().st_size} 字节")
            print(f"本轮 OCR {pages} 页，预计 USD {cost}；异常页重试可能另计，图文校对按 token 计费。")
            model = config.get("DEEPSEEK_REVIEW_MODEL")
            if not config.get("DEEPSEEK_API_KEY") or model != settings["review_model"] or config.get("DEEPSEEK_BASE_URL") != "https://api.deepseek.com":
                raise ValueError("请检查 .env 中的 API Key、官方地址和指定 Flash 模型")
            print(UPLOAD_PROMPT, flush=True)
            if input().strip().lower() != "y":
                return 2
            with httpx.Client(base_url=config["DEEPSEEK_BASE_URL"],
                              headers={"Authorization":"Bearer "+config["DEEPSEEK_API_KEY"]},
                              timeout=httpx.Timeout(200,connect=15,write=120)) as client:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    while pending:
                        batch = pending[:2]
                        list(pool.map(lambda j: process(folder,j,client), batch))
                        with database(folder) as db:
                            if db.execute("SELECT 1 FROM jobs WHERE detail LIKE '402 %' AND state='error'").fetchone():
                                print("API 余额不足。充值后用 resume --retry-job 重试相应分块。")
                                return 1
                            pending = db.execute("SELECT * FROM jobs WHERE state='pending'").fetchall()
                for n in range(1,count+1):
                    stem = f"p{n:05}"
                    path = folder / "pages" / (stem+".json")
                    target = folder / "proofreading" / (stem+".json")
                    if target.exists() or not path.exists():
                        continue
                    row = load(path)
                    if row["ocr_status"] == "stop":
                        raw_dir = folder / "proofreading/raw"
                        attempts = len(list(raw_dir.glob(stem+"-*.json")))
                        if attempts >= 3:
                            continue
                        raw = raw_dir/f"{stem}-{attempts+1}.json"
                        save_json(raw, {"state":"sending","source_page":n})
                        result = review_page(client,model,row,folder/"assets/original"/(stem+".png"),raw)
                        save_json(target,result)
                        print(f"Flash 已校对来源 PDF 第 {n} 页", flush=True)
        for n in range(1,count+1):
            name = f"p{n:05}.json"
            path = folder/"pages"/name
            if not path.exists() or load(path)["ocr_status"] != "stop" or not (folder/"proofreading"/name).exists():
                print("存在未完成页，请用 review 查看原页、分块状态与原因。")
                return 1
        report(folder)
        export(folder)
    return 0
