import json
import re
from collections import Counter

import httpx

from .book import write


REGION = re.compile(r"<｜ref｜>(.*?)<｜/ref｜>\s*<｜box｜>(.*?)<｜/box｜>", re.S)


class ServiceError(ValueError):
    def __init__(self, detail):
        self.code = detail.get("code")
        self.kind = detail.get("type")
        super().__init__("OCR 服务端返回错误对象")


def normalize(result, first, last):
    pages = result.get("pages", [])
    counts = Counter(p.get("index") for p in pages)
    indexed = {p.get("index"): p for p in pages}
    expected = set(range(last - first + 1))
    mismatch = result.get("page_count") != len(expected) or set(counts) != expected
    for index in sorted(expected):
        page = indexed.get(index, {})
        raw = page.get("text", "")
        regions = []
        for match in REGION.finditer(raw):
            try:
                boxes = json.loads(match[2])
            except ValueError:
                boxes = None
            regions.append(dict(label=match[1], boxes=boxes, marker=match[0]))
        status = page.get("finish_reason", "missing")
        if counts[index] > 1:
            status = "duplicate"
        elif status == "stop" and mismatch:
            status = "page_count_mismatch"
        elif status == "stop" and not raw.strip():
            status = "empty"
        markdown = raw.replace("\r\n", "\n").replace("\r", "\n")
        markdown = "\n".join(line.rstrip("\t") for line in markdown.split("\n"))
        def category(labels):
            return [r for r in regions if r["label"].strip().lower() in labels]
        yield dict(source_page=first + index, raw_text=raw, normalized_markdown=markdown,
                   layout_regions=regions, formulas=category({"formula", "equation"}),
                   tables=category({"table"}), figures=category({"figure", "image", "diagram", "chart"}),
                   ocr_status=status)


def recognize(client, file, raw_path):
    with file.open("rb") as stream:
        response = client.post("/v1/tools/ocr", data={"purpose": "rich_layout_recognition"},
                               files={"file": (file.name, stream, "application/pdf")})
    write(raw_path, response.content)
    response.raise_for_status()
    result = response.json()
    if "error" in result:
        raise ServiceError(result["error"])
    if "pages" not in result:
        raise ValueError("OCR 返回错误，详见本次原始响应")
    return result
