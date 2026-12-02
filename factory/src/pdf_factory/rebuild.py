"""Pilot for placing rebuilt PDF regions on blank A4 pages."""
import json
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pymupdf
from PIL import Image

from .book import digest, save_json, write
from .clarity import clean_figure_paper
from .export import corrected_text
from .inline_markup import superscript_references
from .layout import SECTION, blocks
from .line_alignment import align_text, compact, recover_missing_rows, scan_line, source_lines
from .print_geometry import display_fraction_limits, equation_geometry, print_rules
from .table_layout import physical_table, table_cells


WIDTH, HEIGHT = 210 * 72 / 25.4, 297 * 72 / 25.4
FIGURES = {"image", "chart", "diagram", "figure"}
PROSE = {"text", "ref_text", "page_footnote", "title", "header", "footer",
         "page_number", "caption", "image_caption", "chart_caption", "table_caption"}
TEXT_NODES = {
    "Plain", "Para", "Str", "Space", "SoftBreak", "LineBreak", "Emph",
    "Strong", "Superscript", "Subscript", "Math", "InlineMath", "DisplayMath",
    "BulletList", "OrderedList", "Decimal", "Period", "DefaultStyle", "DefaultDelim",
    "LowerAlpha", "UpperAlpha", "LowerRoman", "UpperRoman", "OneParen", "TwoParens",
    "Quoted", "SingleQuote", "DoubleQuote",
}
MATH_COMMANDS = {
    "frac", "sqrt", "sum", "int", "prod", "cdot", "times", "geq", "geqslant",
    "le", "ge", "leq", "leqslant", "pm", "approx", "infty", "left", "right", "mathrm",
    "mathbf", "mathit", "text", "tag", "alpha", "beta", "gamma", "delta",
    "theta", "lambda", "mu", "pi", "sigma", "phi", "omega", "Omega",
    "displaystyle", "limits", "nolimits",
    "in", "Rightarrow", "Leftrightarrow", "to", "bar", "overline",
    "quad", "gg", "tau", "ln", "max",
    "varepsilon", "prime", "Delta", "sim", "circ", "xi", "AA", "ast", "star",
}
MATH_ENVIRONMENTS = {"array", "aligned", "gathered", "cases", "matrix", "pmatrix", "bmatrix"}
PREAMBLE = r"""
\RequirePackage{fix-cm}
\documentclass[a4paper]{article}
\usepackage{fontspec,xeCJK,amsmath,amssymb,graphicx}
\setmainfont{Cambria}
\setCJKmainfont[BoldFont=SimHei]{SimSun}
\setlength\unitlength{1bp}
\hoffset=-1in
\voffset=-1in
\newsavebox{\regionbox}
\newdimen\regionsize
\newdimen\regionleading
\ExplSyntaxOn
\cs_new_protected:Npn \fitLineSize #1
  {
    \dim_set:Nn \regionsize
      { \fp_to_dim:n { floor(10 * \dim_to_fp:n{\regionsize} *
          \dim_to_fp:n{#1bp} / \dim_to_fp:n{\wd\regionbox}) / 10 } }
  }
\ExplSyntaxOff
\providecommand{\tightlist}{\setlength{\itemsep}{0pt}\setlength{\parskip}{0pt}}
\newcommand{\placeInk}[5]{%
  \put(#1,-#2){\makebox(0,0)[lt]{\resizebox*{#3bp}{#4bp}{#5}}}}
\newcommand{\placeLine}[7]{%
  \put(#1,-#2){\hbox{%
    \regionsize=#4bp\relax
    \def\fitline{\sbox{\regionbox}{\fontsize{\regionsize}{\regionsize}\selectfont #6}}%
    \fitline
    \ifdim\wd\regionbox>#3bp
      \fitLineSize{#3}%
      \ifdim\regionsize<4bp
        \PackageError{PDF Factory}{Line #5 too narrow to typeset}{Review OCR line coordinates}%
      \fi
      \fitline
    \fi
    \loop\ifdim\wd\regionbox>#3bp
      \advance\regionsize by -0.10bp
      \ifdim\regionsize<4bp
        \PackageError{PDF Factory}{Line #5 too narrow to typeset}{Review OCR line coordinates}%
      \fi
      \fitline
    \repeat
    \typeout{PDFFACTORY-LINE #5 \the\regionsize}%
    \ifnum#7=1\relax\hbox to0pt{\hss\usebox{\regionbox}\hss}%
    \else\usebox{\regionbox}\fi}}}
\newcommand{\placeRegion}[7]{%
  \put(#1,-#2){\makebox(0,0)[lt]{%
    \regionsize=#5bp\relax \regionleading=#6bp\relax
    \def\fitregion{\sbox{\regionbox}{\begin{minipage}{#3bp}%
      \setlength\parindent{0pt}\setlength\parskip{0pt}%
      \setlength\abovedisplayskip{0pt}\setlength\belowdisplayskip{0pt}%
      \setlength\abovedisplayshortskip{0pt}\setlength\belowdisplayshortskip{0pt}%
      \fontsize{\regionsize}{\regionleading}\selectfont #7%
    \end{minipage}}}%
    \fitregion
    \loop\ifdim\dimexpr\ht\regionbox+\dp\regionbox\relax>#4bp
      \regionsize=.94\regionsize \regionleading=.94\regionleading
      \ifdim\regionsize<5bp
        \PackageError{PDF Factory}{Region too small to typeset}{Review OCR coordinates}%
      \fi
      \fitregion
    \repeat
    \usebox{\regionbox}}}}
\begin{document}
"""


def checked_nodes(value):
    if isinstance(value, list):
        for item in value:
            checked_nodes(item)
    elif isinstance(value, dict):
        if value["t"] not in TEXT_NODES:
            raise ValueError(f"试排暂不支持 Pandoc 元素 {value['t']}")
        if value["t"] == "Math":
            expression = value["c"][1]
            validate_math(expression)
        checked_nodes(value.get("c"))


def validate_math(expression):
    environments = re.findall(r"\\(begin|end)\{([A-Za-z]+)\}", expression)
    stack = []
    for action, name in environments:
        if name not in MATH_ENVIRONMENTS or (action == "end" and (not stack or stack[-1] != name)):
            raise ValueError("公式含未验证的 TeX 环境")
        if action == "begin":
            stack.append(name)
        else:
            stack.pop()
    if stack or re.search(r"\\begin\{array\}(?!\s*\{[lcr]+\})", expression):
        raise ValueError("公式环境不完整或有未验证的列格式")
    remaining = re.sub(r"\\(?:begin|end)\{[A-Za-z]+\}", "", expression)
    if environments:
        remaining = remaining.replace(r"\\", "").replace("&", "")
    remaining = re.sub(r"\\[#%$&]", "", remaining)
    commands = set(re.findall(r"\\([A-Za-z]+)", remaining))
    if commands - MATH_COMMANDS or re.search(r"[#%$&]|\^\^|\\(?![A-Za-z ,;!{}])", remaining):
        raise ValueError(f"公式含未验证的 TeX 语法 {sorted(commands - MATH_COMMANDS)}")
    depth = 0
    for token in re.finditer(r"\\[{}]|[{}]", remaining):
        depth += {"{": 1, "}": -1}.get(token[0], 0)
        if depth < 0:
            break
    if depth:
        raise ValueError("公式的分组括号不平衡")


def fragment(pandoc, content, single_line=False, label=None):
    command = [pandoc, "--sandbox"]
    if label in {"text", "caption", "chart_caption", "image_caption"}:
        content = superscript_references(content)
    reader = "markdown-raw_tex-raw_html-yaml_metadata_block-latex_macros-inline_notes+tex_math_single_backslash"
    parsed = subprocess.run(command + ["-f", reader,
                                      "-t", "json"], input=(("x" if single_line else "") + content).encode("utf8"), check=True,
                            capture_output=True, timeout=20)
    document = json.loads(parsed.stdout)
    latex = latex_blocks(pandoc, document["pandoc-api-version"], document["blocks"])
    if single_line:
        if not latex.startswith("x"):
            raise ValueError("正文单行转换失败")
        latex = latex[1:]
    if label == "title":
        latex = r"\textbf{" + latex + "}"
    return latex


def latex_blocks(pandoc, api_version, blocks):
    checked_nodes(blocks)
    document = {"pandoc-api-version": api_version, "meta": {}, "blocks": blocks}
    rendered = subprocess.run([pandoc, "--sandbox", "-f", "json", "-t", "latex", "--wrap=none"],
                              input=json.dumps(document).encode("utf8"), check=True,
                              capture_output=True, timeout=20)
    return rendered.stdout.decode("utf8").strip()


def typography(page, clip, label, scale):
    default = (11.4, 14.6)
    if label not in {"text", "ref_text", "page_footnote"}:
        return 10.1, 12.3
    pixels = page.get_pixmap(dpi=160, clip=clip, colorspace=pymupdf.csGRAY, alpha=False)
    if pixels.height < 5 or pixels.width < 5:
        return default
    img = np.frombuffer(pixels.samples, dtype=np.uint8).reshape(pixels.height, pixels.width)
    ink = (img < 157).sum(axis=1) >= max(2, pixels.width * 0.025)
    padded = np.pad(ink.astype(np.uint8), (1, 1))
    edges = np.flatnonzero(padded[1:] != padded[:-1]).reshape(-1, 2)
    centers = [0.5 * (start + end) for start, end in edges if end - start >= 4]
    gaps = np.diff(centers) * (72 / 160) * scale
    gaps = gaps[(gaps >= 10) & (gaps <= 24)]
    if not len(gaps):
        return default
    leading = float(np.median(gaps))
    return min(12.2, max(10.8, leading * 0.81)), min(17, leading)


def place_ink(box, scaled, latex):
    left, top, scale = scaled
    x, y, width, height = left + box.x0 * scale, top + box.y0 * scale, box.width * scale, box.height * scale
    return rf"\placeInk{{{x:.4f}}}{{{y:.4f}}}{{{width:.4f}}}{{{height:.4f}}}{{{latex}}}"


def place_line(record, latex, fitted_lines, centered=False):
    identifier = len(fitted_lines) + 1
    fitted_lines[identifier] = record
    return (rf"\placeLine{{{record['x_bp']:.4f}}}{{{record['baseline_bp']:.4f}}}"
            rf"{{{record['width_limit_bp']:.4f}}}{{{record['estimated_size_bp']:.2f}}}"
            rf"{{{identifier}}}{{{latex}}}{{{int(centered)}}}")


def pilot(folder, page_numbers):
    manifest = json.loads((folder / "manifest.json").read_bytes())
    source = Path(manifest["source"])
    if digest(source) != manifest["sha256"]:
        raise ValueError("源文件摘要不匹配")
    if not page_numbers or any(n < 1 or n > manifest["page_count"] for n in page_numbers):
        raise ValueError("请选择有效的来源页")
    overrides_file = folder / "rebuild_overrides.json"
    overrides = json.loads(overrides_file.read_bytes()) if overrides_file.exists() else []
    import pypandoc

    pandoc = pypandoc.get_pandoc_path()
    engine = shutil.which("xelatex")
    if not engine:
        raise ValueError("需要 XeLaTeX")
    stem = "rebuild_20" if manifest["page_count"] == 20 and page_numbers == list(range(1, 21)) else "rebuild_pilot"
    destination = folder / f"{stem}.pdf"
    provenance = []
    line_source = folder / "book_searchable.pdf"
    if not line_source.exists():
        raise ValueError("先运行 searchable 生成原页的本地行坐标")
    with (TemporaryDirectory(dir=folder) as temp, pymupdf.open(source) as original,
          pymupdf.open(line_source) as locator):
        if len(locator) != len(original):
            raise ValueError("本地行坐标页数与原件不一致")
        stage = Path(temp).absolute()
        pages = []
        page_rules = []
        outline = []
        fitted_lines = {}
        for result_page, number in enumerate(page_numbers, 1):
            page = original[number - 1]
            line_page = locator[number - 1]
            if line_page.rect != page.rect or line_page.rotation != page.rotation:
                raise ValueError(f"来源第 {number} 页与行坐标的页面尺寸或方向不一致")
            name = f"p{number:05}.json"
            row = json.loads((folder / "pages" / name).read_bytes())
            proof = json.loads((folder / "proofreading" / name).read_bytes())
            if row["ocr_status"] != "stop":
                raise ValueError(f"来源第 {number} 页 OCR 未完成")
            if any(len(region["boxes"] or []) != 1 for region in row["layout_regions"]):
                raise ValueError(f"来源第 {number} 页含待复核的多框或无框区域")
            content, _ = corrected_text(row, proof)
            scale = min(WIDTH / page.rect.width, HEIGHT / page.rect.height)
            width, height = page.rect.width * scale, page.rect.height * scale
            left, top = (WIDTH - width) / 2, (HEIGHT - height) / 2
            regions = list(blocks(content))
            applied_overrides = {}
            for override in (item for item in overrides if item["source_page"] == number):
                expected_label = override.get("label", "equation")
                indices = [i for i, (label, box, _) in enumerate(regions)
                           if label == expected_label and box == override["box"]]
                if len(indices) != 1:
                    raise ValueError(f"来源第 {number} 页的人工校对区域无法唯一匹配")
                index = indices[0]
                label, box, contents = regions[index]
                if "suffix" in override and not contents.endswith(override["suffix"]):
                    raise ValueError(f"来源第 {number} 页的待补正文与原识别结果不一致")
                contents = override.get("latex", contents + override.get("append", ""))
                for edit in override.get("replacements", []):
                    if not edit["original"] or contents.count(edit["original"]) != 1:
                        raise ValueError(f"来源第 {number} 页的人工校对文字无法唯一匹配")
                    contents = contents.replace(edit["original"], edit["revised"], 1)
                regions[index] = (label, override.get("bounds", box), contents)
                applied_overrides[index] = override
            rules = []
            for kind, (start, end, thickness) in print_rules(page, regions):
                start = (left + start[0] * scale, top + start[1] * scale)
                end = (left + end[0] * scale, top + end[1] * scale)
                rule = {"source_page": number, "label": kind, "placement": "vector_rule",
                        "start_bp": start, "end_bp": end, "thickness_bp": thickness * scale}
                rules.append(rule)
                provenance.append(rule)
            page_rules.append(rules)
            commands = []
            for index, (label, box, text) in enumerate(regions):
                if box is None:
                    raise ValueError(f"来源第 {number} 页含无法定位的区域")
                x0, y0, x1, y1 = box
                x, y = left + x0 * width / 1000, top + y0 * height / 1000
                w, h = (x1 - x0) * width / 1000, (y1 - y0) * height / 1000
                clip = pymupdf.Rect(x0 * page.rect.width / 1000, y0 * page.rect.height / 1000,
                                    x1 * page.rect.width / 1000, y1 * page.rect.height / 1000)
                record = {"source_page": number, "label": label, "box": box}
                if index in applied_overrides:
                    kind = "manual_formula_review" if label == "equation" else "manual_text_review"
                    record[kind] = applied_overrides[index]["reason"]
                    record["original_region_box"] = applied_overrides[index]["box"]
                heading = SECTION.match(text.strip()) if label == "title" else None
                if heading:
                    previous_level = outline[-1][0] if outline else 0
                    level = min(max(1, heading[0].count(".")), previous_level + 1)
                    outline.append([level, text.splitlines()[0], result_page, y])
                equation = equation_geometry(page, clip, text) if label in {"equation", "formula"} else None
                if label in FIGURES:
                    filename = f"figure-{number}-{index}.png"
                    crop = page.get_pixmap(dpi=350, clip=clip, alpha=False, colorspace=pymupdf.csRGB)
                    samples = np.frombuffer(crop.samples, dtype=np.uint8).reshape(crop.height, crop.width, 3)
                    cleaned = clean_figure_paper(samples)
                    Image.fromarray(cleaned).save(stage / filename)
                    assets = folder / "assets/figures"
                    basename = f"rebuild-p{number:05}-{index}"
                    write(assets / f"{basename}-original.png", crop.tobytes("png"))
                    write(assets / f"{basename}-denoised.png", (stage / filename).read_bytes())
                    record["placement"] = "denoised_crop"
                    record["original_crop"] = f"assets/figures/{basename}-original.png"
                    record["denoised_crop"] = f"assets/figures/{basename}-denoised.png"
                    commands.append(rf"\put({x:.4f},-{y:.4f}){{\makebox(0,0)[lt]{{\includegraphics[width={w:.4f}bp,height={h:.4f}bp,keepaspectratio]{{{filename}}}}}}}")
                elif label == "table":
                    api_version, cells = table_cells(pandoc, text)
                    grid = physical_table(page, line_page, clip, len(cells), len(cells[0]))
                    if grid is None:
                        raise ValueError(f"来源第 {number} 页表格的原版行列位置需要复核")
                    first_x, centers, baselines, borders = grid
                    record["placement"] = "table_cells"
                    record["dimensions"] = [len(cells), len(cells[0])]
                    record["cells"] = []
                    bounds = [clip.x0, *((a + b) / 2 for a, b in zip(centers[:-1], centers[1:], strict=True)), clip.x1]
                    for row_index, (baseline, row_cells) in enumerate(zip(baselines, cells, strict=True)):
                        for column, cell in enumerate(row_cells):
                            latex = latex_blocks(pandoc, api_version, cell)
                            if not latex:
                                continue
                            centered = column > 0
                            anchor = centers[column] if centered else first_x
                            available = (2 * min(anchor - bounds[column], bounds[column + 1] - anchor)
                                         if centered else bounds[column + 1] - first_x)
                            cell_record = {"row": row_index, "column": column, "x_bp": left + anchor * scale,
                                           "baseline_bp": top + baseline * scale, "width_limit_bp": available * scale,
                                           "estimated_size_bp": 9.0 * scale}
                            if row_index == 0:
                                latex = r"\textbf{" + latex + "}"
                            commands.append(place_line(cell_record, latex, fitted_lines, centered))
                            record["cells"].append(cell_record)
                    for start, end, thickness in borders:
                        rule = {"source_page": number, "label": "table_rule", "placement": "vector_rule",
                                "start_bp": (left + start[0] * scale, top + start[1] * scale),
                                "end_bp": (left + end[0] * scale, top + end[1] * scale),
                                "thickness_bp": thickness * scale}
                        rules.append(rule)
                        provenance.append(rule)
                elif equation:
                    math, ink, tag, tag_ink = equation
                    layout = left, top, scale
                    if ink.height >= 0.45 * ink.width:
                        display_math = display_fraction_limits(math)
                        if display_math != math:
                            record["formula_style"] = "stacked_fraction_limits"
                            math = display_math
                    latex = fragment(pandoc, "$" + math + "$", single_line=True)
                    latex = latex.replace(r"\(", r"\(\displaystyle ", 1)
                    commands.append(place_ink(ink, layout, latex))
                    record["placement"] = "equation_ink"
                    record["formula_ink_source_pt"] = tuple(ink)
                    if tag:
                        commands.append(place_ink(tag_ink, layout, fragment(pandoc, tag, single_line=True)))
                        record["tag"] = tag
                        record["tag_ink_source_pt"] = tuple(tag_ink)
                elif text:
                    excluded_boxes = applied_overrides.get(index, {}).get("exclude", [])
                    exclusions = [pymupdf.Rect(a * width / scale / 1000, b * height / scale / 1000,
                                               c * width / scale / 1000, d * height / scale / 1000)
                                  for a, b, c, d in excluded_boxes]
                    lines = source_lines(page, line_page, clip, exclusions) if label in PROSE else []
                    aligned = align_text(text, lines) if lines else None
                    if not aligned and label == "page_number" and text.isdecimal():
                        detected = scan_line(page, clip)
                        if detected:
                            lines, aligned = [detected], [text]
                    if not lines and label in PROSE and clip.height <= 16 and len(compact(text)[0]) <= 12:
                        detected = scan_line(page, clip)
                        if detected:
                            lines, aligned = [detected], [text]
                    if not aligned and len(lines) == 1 and clip.height <= 16 and "\n" not in text:
                        # A single short box has no break to infer, even when local OCR drops subscripts.
                        aligned = [re.sub(r"^[-*]\s+", "• ", text)]
                    placement, inferred = [], 0
                    if all(line.right - line.x >= 4 for line in lines):
                        if aligned:
                            placement, inferred = recover_missing_rows(page, clip, lines, aligned)
                        elif lines:
                            candidate = align_text(text, lines, allow_missing=True)
                            if candidate:
                                recovered, inferred = recover_missing_rows(page, clip, lines, candidate)
                                if inferred:
                                    placement = recovered
                    if placement:
                        record["placement"] = "line"
                        record["lines"] = []
                        if inferred:
                            record["line_breaks_to_review"] = inferred
                        for line, segment in placement:
                            typeset = fragment(pandoc, segment, single_line=True, label=label)
                            line_x = left + line.x * scale
                            baseline = top + line.baseline * scale
                            line_width = (line.right - line.x + 1) * scale
                            size = line.size * scale
                            line_record = {"x_bp": line_x, "baseline_bp": baseline, "estimated_size_bp": size,
                                           "width_limit_bp": line_width, "text": segment}
                            commands.append(place_line(line_record, typeset, fitted_lines))
                            record["lines"].append(line_record)
                    else:
                        record["placement"] = "review"
                        typeset = fragment(pandoc, text, label=label)
                        size, leading = typography(page, clip, label, scale)
                        commands.append(rf"\placeRegion{{{x:.4f}}}{{{y:.4f}}}{{{w:.4f}}}{{{h:.4f}}}"
                                        rf"{{{size:.2f}}}{{{leading:.2f}}}{{{typeset}}}")
                provenance.append(record)
            pages.append("\\shipout\\hbox{\\begin{picture}(0,0)\n" + "\n".join(commands) + "\n\\end{picture}}")
        tex = PREAMBLE + "\n".join(pages) + "\n\\end{document}\n"
        (stage / "pilot.tex").write_text(tex, encoding="utf8")
        result = subprocess.run([engine, "-no-shell-escape", "-halt-on-error", "-interaction=nonstopmode", "pilot.tex"],
                                cwd=stage, capture_output=True, timeout=120)
        log = result.stdout.decode("utf8", "replace")
        if result.returncode:
            error_log = log + "\n" + result.stderr.decode("utf8", "replace")
            write(folder / f"{stem}_xelatex_error.log", error_log.encode("utf8"))
            raise ValueError(error_log[-1800:])
        sizes = re.findall(r"PDFFACTORY-LINE (\d+) ([\d.]+)pt", log)
        if len(sizes) != len(fitted_lines):
            raise ValueError("正文实排字号记录不完整")
        for line_id, size in sizes:
            fitted_lines[int(line_id)]["size_bp"] = float(size) * 72 / 72.27
        with pymupdf.open(stage / "pilot.pdf") as pdf:
            if len(pdf) != len(page_numbers) or not all(p.get_text().strip() for p in pdf):
                raise ValueError("试排页数或文字层校验失败")
            pdf.set_page_labels([{"startpage": i, "prefix": f"Source {n}"} for i, n in enumerate(page_numbers)])
            if outline:
                pdf.set_toc(outline)
            for page, rules in zip(pdf, page_rules, strict=True):
                for rule in rules:
                    page.draw_line(rule["start_bp"], rule["end_bp"], width=rule["thickness_bp"],
                                   color=(0.22, 0.22, 0.22))
            write(destination, pdf.tobytes(garbage=4, deflate=True))
    save_json(folder / f"{stem}_regions.json", provenance)
    return destination
