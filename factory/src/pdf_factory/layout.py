import json
import os
import re
from collections import Counter
from uuid import uuid4

import pymupdf

from .book import digest
from .clarity import improve_page_scan
from .ocr import REGION


SECTION = re.compile(r"^(?:第\s*[\d一二三四五六七八九十百]+\s*章|\d+(?:\.\d+)+\s*[^\d.])")


def blocks(content):
    matches = list(REGION.finditer(content))
    end = matches[0].start() if matches else len(content)
    if content[:end].strip():
        yield "", None, content[:end]
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(content)
        text = content[match.end():end].strip()
        try:
            boxes = json.loads(match[2])
            box = boxes[0]
            x0, y0, x1, y1 = box
            if not (0 <= x0 < x1 <= 1000 and 0 <= y0 < y1 <= 1000):
                box = None
        except (ValueError, IndexError, KeyError, TypeError):
            box = None
        yield match[1].strip().lower(), box, text


def put_block(page, box, text, font):
    # The OCR box is in display coordinates. PDF insertion uses unrotated coordinates.
    size = min(11, box.height / 1.4)
    width_at_unit_size = box.width / size
    lines = []
    for paragraph in text.splitlines():
        if not paragraph.strip():
            continue
        line = []
        width = 0
        for character, advance in zip(paragraph, font.char_lengths(paragraph, fontsize=1)):
            if line and width + advance > width_at_unit_size:
                lines.append("".join(line))
                line = []
                width = 0
            line.append(character)
            width += advance
        if line:
            lines.append("".join(line))
    if not lines:
        return
    step = box.height / len(lines)
    height = min(size, step * 0.78)
    for index, line in enumerate(lines):
        width = font.text_length(line, fontsize=height)
        size = min(height, height * box.width / width) if width > 0 else height
        anchor = pymupdf.Point(box.x0, box.y0 + step * index + height) * page.derotation_matrix
        page.insert_text(anchor, line, fontsize=size, fontname="china-s",
                         render_mode=3, rotate=page.rotation)


def layout_pdf(source, expected_digest, destination, pages, improve_scans=False):
    if digest(source) != expected_digest:
        raise ValueError("源文件摘要不匹配")
    font = pymupdf.Font("china-s")
    temporary = destination.with_name(f".{destination.stem}-{uuid4().hex}.pdf")
    try:
        with pymupdf.open(source) as doc:
            if len(doc) != len(pages):
                raise ValueError("来源页与 OCR 页数不一致")
            if improve_scans:
                page_images = [page.get_image_info(xrefs=True) for page in doc]
                counts = Counter(image["xref"] for images in page_images for image in images)
                shared_images = {xref for xref, count in counts.items() if count > 1}
            outline = []
            improved_pages = 0
            for page, content in zip(doc, pages, strict=True):
                native = [pymupdf.Rect(word[:4]) * page.rotation_matrix for word in page.get_text("words")]
                width, height = page.rect.width, page.rect.height
                figures = []
                for label, bounds, text in blocks(content):
                    if bounds is None and native:
                        continue
                    x0, y0, x1, y1 = bounds or (35, 35, 965, 965)
                    box = pymupdf.Rect(x0 * width / 1000, y0 * height / 1000,
                                       x1 * width / 1000, y1 * height / 1000)
                    if bounds and label in {"figure", "image", "diagram", "chart", "table"}:
                        figures.append(box)
                    if not text.strip():
                        continue
                    title = text.splitlines()[0].strip()
                    section = SECTION.match(title) if label == "title" else None
                    if section:
                        previous_level = outline[-1][0] if outline else 0
                        level = min(max(1, section[0].count(".")), previous_level + 1)
                        outline.append([level, title, page.number + 1, box.y0])
                    if any(box.contains((word.tl + word.br) / 2) for word in native):
                        continue
                    put_block(page, box, text, font)
                if improve_scans:
                    improved_pages += improve_page_scan(page, page_images[page.number], shared_images, figures)
            if outline and not doc.get_toc():
                doc.set_toc(outline)
            doc.save(temporary, garbage=4, deflate=True)
        os.replace(temporary, destination)
        if improve_scans:
            print(f"原位增强扫描图 {improved_pages}/{len(pages)} 页")
    finally:
        temporary.unlink(missing_ok=True)
