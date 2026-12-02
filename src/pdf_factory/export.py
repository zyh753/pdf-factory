import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from .book import enhance, write
from .layout import layout_pdf
from .ocr import REGION


def corrected_text(row, proof):
    content = row["normalized_markdown"]
    applied = []
    for task in ("text", "math"):
        for edit in proof["tasks"][task]:
            old, new = edit["original"], edit["revised"]
            confidence = edit.get("confidence")
            certain = ((type(confidence) in (float, int) and 0.95 <= confidence <= 1)
                       or str(confidence).casefold() == "high")
            if (not edit.get("uncertain") and certain and isinstance(old, str) and old
                    and isinstance(new, str) and new and new != old and content.count(old) == 1
                    and "<｜" not in old):
                content = content.replace(old, new, 1)
                applied.append(edit)
    return content, applied


def markdown(folder, row, proof, numbered_source=False):
    page = row["source_page"]
    name = f"p{page:05}.png"
    content, _ = corrected_text(row, proof)
    for index, region in enumerate(row["layout_regions"]):
        if region not in row["figures"] and region["label"].strip().lower() != "chart":
            continue
        images = []
        for number, box in enumerate(region["boxes"] or []):
            if len(box) != 4 or not (0 <= box[0] < box[2] <= 1000 and 0 <= box[1] < box[3] <= 1000):
                raise ValueError(f"第 {page} 页图框错误")
            for kind in ("original", "enhanced"):
                with Image.open(folder / "assets/original" / name) as img:
                    x, y, right, bottom = box
                    area = (int(x*img.width/1000), int(y*img.height/1000),
                            math.ceil(right*img.width/1000), math.ceil(bottom*img.height/1000))
                    target = Path("assets/figures") / f"p{page:05}-{index}-{number}-{kind}.png"
                    (folder / target).parent.mkdir(parents=True, exist_ok=True)
                    crop = img.crop(area)
                    if kind == "enhanced":
                        pixels = cv2.cvtColor(np.asarray(crop.convert("RGB")), cv2.COLOR_RGB2BGR)
                        crop = Image.fromarray(cv2.cvtColor(enhance(pixels), cv2.COLOR_BGR2RGB))
                    crop.save(folder / target)
                    if kind == "original":
                        width_mm = min(crop.width * 25.4 / 300, 166, 205 * crop.width / crop.height)
                        images.append(f"![]({target.as_posix()}){{width={width_mm:.2f}mm}}")
        if not images:
            raise ValueError(f"第 {page} 页插图缺少坐标")
        content = content.replace(region["marker"], "\n\n" + "\n\n".join(images) + "\n\n", 1)
    known = {"title", "text", "table", "equation", "formula", "caption", "header", "footer",
             "chart_caption", "image_caption", "page_footnote", "ref_text", "page_number"}
    content = re.sub(r"<｜ref｜>(?:header|page_number)<｜/ref｜>\s*<｜box｜>.*?<｜/box｜>[^\n<]*", "", content)
    def replace(match):
        label = match[1].strip().lower()
        if label == "title":
            return "\n\n# "
        return "\n\n" if label in known else match[0]
    content = REGION.sub(replace, content)
    def source_heading(match):
        title = match[1].strip()
        number = re.match(r"^(\d+(?:\.\d+)+)(?:\s|(?=[^\d.]))", title)
        if number:
            level = min(6, number[1].count("."))
        elif re.match(r"^第\s*[\d一二三四五六七八九十百]+\s*章", title):
            level = 1
        else:
            if not numbered_source:
                return "# " + title
            level = 3
        return "#" * level + " " + title + " {.unnumbered}"
    content = re.sub(r"(?m)^#[ \t]+([^\n]+)", source_heading, content)
    return f"\n\n来源 PDF 第 {page} 页\n\n" + content


def export(folder, reflow=False):
    manifest = json.loads((folder / "manifest.json").read_bytes())
    numbered_source = False
    for source in (folder / "pages").glob("p*.json"):
        raw = json.loads(source.read_bytes())["raw_text"]
        if re.search(r"<｜ref｜>title<｜/ref｜>\s*<｜box｜>[^<]+<｜/box｜>\s*\d+\.\d+", raw):
            numbered_source = True
            break
    blocks = []
    layout_pages = []
    for page in range(1, manifest["page_count"] + 1):
        stem = f"p{page:05}.json"
        row = json.loads((folder / "pages" / stem).read_bytes())
        if row["ocr_status"] != "stop":
            raise ValueError(f"第 {page} 页 OCR 不完整")
        proof = json.loads((folder / "proofreading" / stem).read_bytes())
        blocks.append(markdown(folder, row, proof, numbered_source))
        layout_pages.append(corrected_text(row, proof)[0])
    write(folder / "book.md", "\n".join(blocks).encode("utf8"))
    if not reflow:
        destination = folder / "book_clear.pdf"
        layout_pdf(Path(manifest["source"]), manifest["sha256"], destination, layout_pages,
                   improve_scans=True)
        return destination
    pandoc = shutil.which("pandoc")
    if not pandoc:
        import pypandoc
        pandoc = pypandoc.get_pandoc_path()
    subprocess.run([pandoc, "book.md", "--from=markdown-raw_tex-raw_html-yaml_metadata_block",
                    "--sandbox", "--pdf-engine=xelatex", "--pdf-engine-opt=-no-shell-escape",
                    "--toc", "--toc-depth=2", "--number-sections", "-M", "toc-title=目录", "-V", "papersize=a4",
                    "-V", "mainfont=Cambria", "-V", "CJKmainfont=SimSun",
                    "-V", "geometry:margin=22mm", "-o", "book_reflow.pending.pdf"],
                   cwd=folder, check=True, timeout=900)
    os.replace(folder / "book_reflow.pending.pdf", folder / "book_reflow.pdf")
    return folder / "book_reflow.pdf"
