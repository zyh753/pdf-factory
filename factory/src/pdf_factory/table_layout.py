import json
import re
import subprocess

import pymupdf

from .line_alignment import source_lines
from .print_geometry import rule_between


def table_cells(pandoc, content):
    if re.search(r"<table[\s>]", content, re.I):
        reader = "html-raw_html+tex_math_single_backslash"
        content = re.sub(r"<eq>(.*?)</eq>", lambda match: r"\(" + match[1] + r"\)", content, flags=re.S)
    else:
        reader = "markdown-raw_tex-raw_html-latex_macros+tex_math_single_backslash"
    result = subprocess.run([pandoc, "--sandbox", "-f", reader, "-t", "json"],
                            input=content.encode("utf8"), capture_output=True, check=True, timeout=20)
    document = json.loads(result.stdout)
    tables = [block["c"] for block in document["blocks"] if block["t"] == "Table"]
    if len(tables) != 1:
        raise ValueError("表格区域没有唯一的结构化表格")
    _, _, columns, head, bodies, foot = tables[0]
    raw_rows = list(head[1])
    for _, _, body_head, items in bodies:
        raw_rows.extend(body_head)
        raw_rows.extend(items)
    raw_rows.extend(foot[1])
    rows = []
    for _, cells in raw_rows:
        if len(cells) != len(columns) or any(rowspan != 1 or colspan != 1 for _, _, rowspan, colspan, _ in cells):
            raise ValueError("当前表格试排需要无合并单元格的矩形表格")
        rows.append([cell[-1] for cell in cells])
    if not rows or not columns:
        raise ValueError("表格没有有效行或列")
    for index, cell in enumerate(rows[0]):
        if single_text(cell) == "符号":
            for row in rows[1:]:
                value = single_text(row[index])
                if value and re.fullmatch(r"[A-Za-z]", value):
                    row[index][0]["c"][0] = {"t": "Math", "c": [{"t": "InlineMath"}, value]}
    return document["pandoc-api-version"], rows


def single_text(blocks):
    if len(blocks) == 1 and blocks[0]["t"] in {"Para", "Plain"}:
        nodes = blocks[0]["c"]
        if len(nodes) == 1 and nodes[0]["t"] == "Str":
            return nodes[0]["c"]
    return None


def physical_table(page, locator, clip, row_count, column_count):
    lines = []
    for block in locator.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
        for line in block.get("lines", []):
            box = pymupdf.Rect(line["bbox"]) * locator.rotation_matrix
            if clip.contains((box.tl + box.br) / 2):
                lines.append(box)
    top = min((line.y0 for line in lines), default=clip.y0)
    header = sorted((line for line in lines if line.y0 <= top + 4), key=lambda box: box.x0)
    if len(header) != column_count:
        return None
    anchors = [(box.x0 + box.x1) / 2 for box in header]
    first_column_right = (header[0].x1 + header[1].x0) / 2 if column_count > 1 else clip.x1
    row_geometry = source_lines(page, locator, pymupdf.Rect(clip.x0, clip.y0, first_column_right, clip.y1 + 1))
    if len(row_geometry) != row_count:
        return None
    row_baselines = [line.baseline for line in row_geometry]
    candidates = (
        rule_between(page, clip.y0 - 3, top + 1.5, 0.30),
        rule_between(page, row_baselines[0] - 3, row_baselines[min(1, row_count - 1)] - 2, 0.30),
        rule_between(page, row_baselines[-1] - 3, clip.y1 + 4, 0.30),
    )
    rules = []
    for rule in candidates:
        if rule and rule not in rules and clip.x0 - 8 <= rule[0][0] < rule[1][0] <= clip.x1 + 8:
            rules.append(rule)
    for index, baseline in enumerate(row_baselines):
        for start, _, _ in rules:
            if 0 <= baseline - start[1] < 1.5:
                row_baselines[index] = start[1] - 2
    return header[0].x0, anchors, row_baselines, rules
