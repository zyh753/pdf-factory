import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

import numpy as np
import pymupdf

from .inline_markup import protected_spans, visible_characters


@dataclass
class SourceLine:
    x: float
    baseline: float
    size: float
    right: float
    text: str


def compact(text):
    letters = []
    positions = []
    for character, index in visible_characters(text):
        for normalized in unicodedata.normalize("NFKC", character).casefold():
            if not normalized.isspace():
                letters.append(normalized)
                positions.append(index)
    return "".join(letters), positions


def source_lines(original, locator, region, exclusions=()):
    candidates = []
    for block in locator.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
        for line in block.get("lines", []):
            rect = pymupdf.Rect(line["bbox"]) * locator.rotation_matrix
            if any((rect & other).get_area() > 0.55 * rect.get_area() for other in exclusions):
                continue
            center = (rect.y0 + rect.y1) / 2
            if region.y0 - 2 <= center <= region.y1 + 2 and rect.x0 < region.x1:
                if (rect & region).width >= 0.55 * rect.width:
                    candidates.append((rect, "".join(span["text"] for span in line["spans"])))
    candidates.sort(key=lambda line: (line[0].y0, line[0].x0))
    groups = []
    for rect, text in candidates:
        previous = groups[-1][0] if groups else None
        overlaps_row = (previous and (previous & rect).width < 3
                        and min(previous.y1, rect.y1) - max(previous.y0, rect.y0)
                        >= 0.58 * min(previous.height, rect.height))
        if previous and (abs(rect.y1 - previous.y1) < 3.5 or overlaps_row):
            previous, previous_text = groups.pop()
            if previous.x0 <= rect.x0:
                text = previous_text + " " + text
            else:
                text += " " + previous_text
            groups.append((previous | rect, text))
        else:
            groups.append((rect, text))
    lines = []
    for index, (rect, text) in enumerate(groups):
        top = max(region.y0 - 2, rect.y0 - 2)
        bottom = min(region.y1 + 2, rect.y1 + 3)
        if index:
            previous = groups[index - 1][0]
            top = max(top, (previous.y1 + rect.y0) / 2)
        if index + 1 < len(groups):
            following = groups[index + 1][0]
            bottom = min(bottom, (rect.y1 + following.y0) / 2)
        if bottom <= top or region.x1 <= rect.x0 - 1:
            continue
        right = min((other.x0 for other in exclusions
                     if other.x0 > rect.x0 and top < other.y1 and bottom > other.y0), default=region.x1)
        clip = pymupdf.Rect(max(region.x0 - 3, rect.x0 - 2), top, min(region.x1, right), bottom)
        measured = scan_line(original, clip)
        if measured:
            # RapidOCR's left edge stays useful when its estimated line width is short.
            measured.x = rect.x0
            measured.text = text
            lines.append(measured)
    return lines


def align_text(text, lines, allow_missing=False):
    text = re.sub(r"(?m)^[ \t]*[-*][ \t]+", "• ", text).strip()
    target, positions = compact(text)
    source_parts = [compact(line.text)[0] for line in lines]
    source = "".join(source_parts)
    if not all(source_parts):
        return None
    matcher = SequenceMatcher(None, source, target, autojunk=False)
    if not target or not source or matcher.ratio() < 0.70:
        return None
    spacing = float(np.median(np.diff([line.baseline for line in lines]))) if len(lines) > 3 else 0
    mapping = matcher.get_opcodes()
    markup_spans = protected_spans(text)
    cut = 0
    source_end = 0
    result = []
    for index, part in enumerate(source_parts):
        source_end += len(part)
        if index == len(lines) - 1:
            boundary = len(text)
        else:
            first, last, start, end = next(
                (a, b, c, d) for _, a, b, c, d in mapping if a < source_end <= b
            )
            offset = round(start + (source_end - first) * (end - start) / (last - first))
            boundary = positions[offset - 1] + 1 if offset else 0
            for a, b in markup_spans:
                if a < boundary < b:
                    boundary = a if a > cut and boundary - a <= b - boundary else b
        segment = text[cut:boundary].strip()
        normalized, _ = compact(segment)
        after_gap = (allow_missing and spacing and index and
                     1.64 * spacing < lines[index].baseline - lines[index - 1].baseline < 2.4 * spacing)
        similarity = SequenceMatcher(None, part, normalized, autojunk=False).ratio()
        if not normalized or similarity < (0.26 if after_gap else 0.54):
            return None
        result.append(segment)
        cut = boundary
    return result


def scan_line(page, clip, minimum_width=0):
    pix = page.get_pixmap(dpi=216, clip=clip, colorspace=pymupdf.csGRAY, alpha=False)
    if not pix.width or not pix.height:
        return None
    pixels = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    ink = pixels < 153
    rows = np.flatnonzero(ink.sum(axis=1) >= max(2, int(pix.width * 0.018)))
    cols = np.flatnonzero(ink.sum(axis=0) >= 2)
    if not rows.size or not cols.size:
        return None
    width = (int(cols[-1]) - int(cols[0]) + 1) / 3
    height = (int(rows[-1]) - int(rows[0]) + 1) / 3
    if width < minimum_width or height < 2:
        return None
    return SourceLine((pix.x + int(cols[0])) / 3, (pix.y + int(rows[-1]) + 1) / 3,
                      min(15, max(6.5, height / 0.88)), (pix.x + int(cols[-1]) + 1) / 3, "")


def split_over_two_lines(text, first_width, second_width):
    # A missing local OCR row can make the neighboring matched span cover both rows.
    widths = np.cumsum([1 if unicodedata.east_asian_width(c) in "FW" else .52 for c in text])
    if len(widths) < 2 or min(first_width, second_width) <= 0:
        return None
    fraction = first_width / (first_width + second_width)
    markup_spans = protected_spans(text)
    candidates = [i for i in range(1, len(text)) if not any(a < i < b for a, b in markup_spans)
                  and not (text[i-1].isascii() and text[i].isascii()
                           and text[i-1].isalnum() and text[i].isalnum())]
    if not candidates:
        return None
    def penalty(index):
        distance = abs(widths[index - 1] - widths[-1] * fraction)
        after = text[index:].lstrip()
        before = text[:index].rstrip()
        if after and after[0] in "，。；：、？！）》】」”":
            distance += 3
        if before and before[-1] in "（《【「“":
            distance += 3
        return distance
    cut = min(candidates, key=penalty)
    return text[:cut].strip(), text[cut:].strip()


def recover_missing_rows(page, region, lines, text):
    if len(lines) < 3:
        return list(zip(lines, text, strict=True)), 0
    gaps = np.diff([line.baseline for line in lines])
    # An isolated doubled gap can dominate the median of a short paragraph.
    shortest = float(np.quantile(gaps, 0.25))
    spacing = float(np.median(gaps[gaps <= 1.45 * shortest])) if shortest > 0 else 0
    if not spacing:
        return list(zip(lines, text, strict=True)), 0
    size = float(np.median([line.size for line in lines]))
    placed = [(lines[0], text[0])]
    inferred = 0
    for previous, current, segment in zip(lines[:-1], lines[1:], text[1:], strict=True):
        gap = current.baseline - previous.baseline
        if 1.64 * spacing < gap < 2.4 * spacing:
            y = previous.baseline + spacing
            clip = pymupdf.Rect(region.x0, y - 0.77 * spacing, region.x1, y + 0.20 * spacing)
            missing = scan_line(page, clip, minimum_width=region.width * 0.18)
            if missing:
                estimate = sum(1 if unicodedata.east_asian_width(c) in "FW" else .52 for c in segment) * size
                if estimate > (current.right - current.x) * 1.15:
                    split = split_over_two_lines(segment, missing.right - missing.x, current.right - current.x)
                    if split:
                        first, segment = split
                        placed.append((missing, first))
                        inferred += 1
        placed.append((current, segment))
    last, segment = placed[-1]
    if region.y1 - last.baseline > 0.72 * spacing:
        y = last.baseline + spacing
        clip = pymupdf.Rect(region.x0, y - 0.77 * spacing,
                            region.x1, min(region.y1 + 2, y + 0.20 * spacing))
        missing = scan_line(page, clip, minimum_width=region.width * 0.10)
        estimate = sum(1 if unicodedata.east_asian_width(c) in "FW" else .52 for c in segment) * size
        if missing and estimate > (last.right - last.x) * 1.15:
            split = split_over_two_lines(segment, last.right - last.x, missing.right - missing.x)
            if split:
                first, second = split
                placed[-1] = (last, first)
                placed.append((missing, second))
                inferred += 1
    for line, _ in placed:
        line.size = min(size * 1.07, max(size * 0.93, line.size))
    return placed, inferred
