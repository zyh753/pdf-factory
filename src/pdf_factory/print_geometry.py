import re

import cv2
import numpy as np
import pymupdf


DPI = 288
PIXELS_PER_POINT = DPI / 72
NUMBER = re.compile(r"\\tag\{(\d+(?:\.\d+)*[a-z]?)\}")


def display_fraction_limits(math):
    """Keep stacked limits when a tall source fraction contains large operators."""
    insertions = set()
    for token in re.finditer(r"\\frac\s*(?=\{)", math):
        position = token.end()
        for _ in range(2):
            position += len(math[position:]) - len(math[position:].lstrip())
            if position == len(math) or math[position] != "{":
                break
            start = position + 1
            depth = 1
            position = start
            while position < len(math) and depth:
                if math[position] == "{":
                    depth += 1
                elif math[position] == "}":
                    depth -= 1
                position += 1
            argument = math[start:position - 1]
            if (not argument.lstrip().startswith(r"\displaystyle")
                    and re.search(r"\\(?:sum|prod)(?![A-Za-z])", argument)):
                insertions.add(start)
    for start in sorted(insertions, reverse=True):
        math = math[:start] + r"\displaystyle " + math[start:]
    return math


def grayscale(page, clip):
    pix = page.get_pixmap(dpi=DPI, clip=clip, colorspace=pymupdf.csGRAY, alpha=False)
    pixels = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    return pix, pixels


def ink_bounds(mask, pix, x_offset=0):
    rows, cols = np.nonzero(mask)
    if not rows.size:
        return None
    return pymupdf.Rect(pix.x + x_offset + int(cols.min()), pix.y + int(rows.min()),
                       pix.x + x_offset + int(cols.max()) + 1, pix.y + int(rows.max()) + 1) / PIXELS_PER_POINT


def equation_geometry(page, clip, text):
    match = re.fullmatch(r"\$\$\s*(.*?)\s*\$\$", text.strip(), re.S)
    if not match:
        return None
    math = match[1]
    tags = list(NUMBER.finditer(math))
    if len(tags) > 1:
        return None
    tag = tags[0] if tags else None
    pix, pixels = grayscale(page, clip)
    ink = pixels < 150
    # Ignore isolated scanner specks without altering formula pixels.
    _, labels, stats, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8))
    present = stats[:, cv2.CC_STAT_AREA] >= 4
    present[0] = False
    ink = present[labels]
    if not tag:
        box = ink_bounds(ink, pix)
        return (math, box, None, None) if box else None
    columns = np.flatnonzero(ink.any(axis=0))
    if columns.size < 4:
        return None
    gaps = np.diff(columns)
    options = np.flatnonzero((columns[1:] > pix.width * 0.55) & (gaps > 6 * PIXELS_PER_POINT))
    if not options.size:
        return None
    largest = options[np.argmax(gaps[options])]
    separator = int((columns[largest] + columns[largest + 1]) // 2)
    body = ink_bounds(ink[:, :separator], pix)
    tag_ink = ink[:, separator:].copy()
    occupied = tag_ink.sum(axis=1) >= 2
    edges = np.flatnonzero(np.diff(np.r_[False, occupied, False])).reshape(-1, 2)
    if not len(edges):
        return None
    first, last = max(edges, key=lambda pair: int(tag_ink[pair[0]:pair[1]].sum()))
    tag_ink[:max(0, first - 1)] = False
    tag_ink[last + 1:] = False
    number = ink_bounds(tag_ink, pix, separator)
    if not body or not number or number.width > clip.width * 0.25:
        return None
    return ((math[:tag.start()] + math[tag.end():]).strip(), body, f"({tag[1]})", number)


def rule_between(page, y0, y1, minimum_fraction):
    if y1 - y0 < 2:
        return None
    pix, pixels = grayscale(page, pymupdf.Rect(0, y0, page.rect.width, y1))
    if not pix.width or not pix.height:
        return None
    ink = (pixels < 175).astype(np.uint8)
    strokes = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, 25), np.uint8))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(strokes)
    matches = [i for i, (_, _, w, h, _) in enumerate(stats[1:], 1)
               if w >= minimum_fraction * pix.width and h <= PIXELS_PER_POINT * 4]
    if not matches:
        return None
    label = max(matches, key=lambda i: stats[i, cv2.CC_STAT_WIDTH])
    rows, cols = np.nonzero(labels == label)
    left, right = int(cols.min()), int(cols.max())
    left_rows = rows[cols <= left + 0.12 * (right - left)]
    right_rows = rows[cols >= right - 0.12 * (right - left)]
    def anchor(x, ys):
        return ((pix.x + x) / PIXELS_PER_POINT,
                (pix.y + float(np.median(ys)) + 0.5) / PIXELS_PER_POINT)
    thickness = min(1.5, max(0.25, len(rows) / (right - left + 1) / PIXELS_PER_POINT))
    return anchor(left, left_rows), anchor(right, right_rows), thickness


def print_rules(page, regions):
    height = page.rect.height / 1000
    header = [box for label, box, _ in regions if box and label in {"header", "page_number"} and box[3] < 115]
    body = [box for label, box, _ in regions if box and label not in {"header", "page_number", "footer"}]
    if header:
        bottom = max(box[3] for box in header)
        following = min((box[1] for box in body if box[1] > bottom), default=115)
        rule = rule_between(page, bottom * height, min(following, bottom + 35) * height, 0.55)
        if rule:
            yield "header_rule", rule
    notes = [box for label, box, _ in regions if box and label == "page_footnote"]
    if notes:
        first = min(box[1] for box in notes)
        previous = max((box[3] for box in body if box[3] < first), default=0)
        rule = rule_between(page, max(previous, first - 38) * height, first * height, 0.11)
        if rule:
            yield "footnote_rule", rule
