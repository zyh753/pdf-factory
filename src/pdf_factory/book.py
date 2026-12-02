import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np
import pymupdf


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temp.write_bytes(data)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def save_json(path, value):
    write(path, json.dumps(value, ensure_ascii=False, indent=2).encode("utf8"))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def import_book(path, output=Path("output")):
    path = path.resolve(strict=True)
    sha = digest(path)
    folder = output / sha
    with pymupdf.open(path) as doc:
        if not doc.is_pdf or doc.needs_pass or not len(doc):
            raise ValueError("需要可读取的非空 PDF")
        pages = []
        for page in doc:
            pages.append(dict(source_page=page.number + 1, width_pt=page.rect.width,
                              height_pt=page.rect.height, rotation=page.rotation,
                              has_text=bool(page.get_text().strip())))
    count = sum(p["has_text"] for p in pages)
    kind = "native" if count == len(pages) else "mixed" if count else "scanned"
    manifest = dict(book_id=sha, sha256=sha, filename=path.name, source=str(path),
                    size_bytes=path.stat().st_size, page_count=len(pages), kind=kind, pages=pages)
    save_json(folder / "manifest.json", manifest)
    return folder


def chunks(doc, folder, batch=20, target=80 * 1024**2):
    start = 0
    while start < len(doc):
        count = min(batch, 1000, len(doc) - start)
        while True:
            with pymupdf.open() as piece:
                piece.insert_pdf(doc, from_page=start, to_page=start + count - 1)
                data = piece.tobytes(garbage=4, deflate=True)
            if len(data) <= target or count == 1:
                break
            count = max(1, count // 2)
        if len(data) > 100 * 1024**2:
            raise ValueError(f"原始页 {start + 1} 单页超出 OCR 接口上限")
        file = folder / "chunks" / f"{start+1:05}-{start+count:05}.pdf"
        write(file, data)
        yield dict(first=start + 1, last=start + count, file=file.relative_to(folder).as_posix(),
                   size_bytes=len(data))
        start += count


def deskew(image):
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    scale = min(1.0, 1100 / max(gray.shape))
    small = cv2.resize(gray, None, fx=scale, fy=scale)
    _, ink = cv2.threshold(small, 0, 1, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    horizontal = float(np.var(ink.mean(axis=1)))
    vertical = float(np.var(ink.mean(axis=0)))
    sideways = bool(ink.mean() > 0.012 and vertical > 2.5 * horizontal)
    edges = cv2.Canny(small, 60, 150)
    lines = cv2.HoughLinesP(edges, 1, np.pi/1800, 45,
                            minLineLength=max(25, small.shape[1]//10), maxLineGap=12)
    angles = []
    if lines is not None:
        for x, y, right, bottom in lines[:, 0]:
            angle = np.degrees(np.arctan2(bottom-y, right-x))
            if abs(angle) <= 7:
                angles.append(angle)
    angle = float(np.median(angles)) if len(angles) >= 5 else 0.0
    height, width = gray.shape
    matrix = cv2.getRotationMatrix2D((width/2, height/2), angle, 1.0)
    if abs(angle) > 0.1:
        image = cv2.warpAffine(image, matrix, (width, height), borderValue=(255, 255, 255))
    return image, {"deskew_degrees": angle, "possible_sideways_text": sideways}


def enhance(pixels):
    filtered = cv2.medianBlur(pixels, 3)
    lab = cv2.cvtColor(filtered, cv2.COLOR_BGR2LAB)
    lab[:, :, 0] = cv2.createCLAHE(2.0, (8, 8)).apply(lab[:, :, 0])
    rgb = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
    return cv2.addWeighted(rgb, 1.25, cv2.GaussianBlur(rgb, (0, 0), 1), -0.25, 0)


def prepare(folder, dpi=300):
    manifest = json.loads((folder / "manifest.json").read_bytes())
    source = Path(manifest["source"])
    if digest(source) != manifest["sha256"]:
        raise ValueError("导入后源文件已变更，请重新导入")
    with pymupdf.open(source) as doc:
        for page in doc:
            name = f"p{page.number + 1:05}.png"
            original = folder / "assets/original" / name
            enhanced = folder / "assets/enhanced" / name
            if not original.exists():
                write(original, page.get_pixmap(dpi=dpi, alpha=False).tobytes("png"))
            geometry = folder / "geometry" / f"p{page.number+1:05}.json"
            if not enhanced.exists() or not geometry.exists():
                pixels = cv2.imdecode(np.frombuffer(original.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
                aligned, orientation = deskew(pixels)
                sharp = enhance(aligned)
                ok, png = cv2.imencode(".png", sharp)
                if not ok:
                    raise ValueError(f"增强图写入失败 {name}")
                write(enhanced, png.tobytes())
                save_json(geometry, dict(source_page=page.number+1, pdf_rotation=page.rotation, **orientation))
        parts = list(chunks(doc, folder))
    save_json(folder / "chunks.json", parts)
    return parts
