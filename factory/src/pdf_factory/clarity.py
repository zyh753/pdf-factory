import math

import cv2
import numpy as np
import pymupdf


def clean_figure_paper(samples):
    """Lighten pale paper texture while holding the dark strokes and their edges."""
    lightness = cv2.cvtColor(samples, cv2.COLOR_RGB2GRAY)
    paper = cv2.morphologyEx(lightness, cv2.MORPH_CLOSE, np.ones((17, 17), np.uint8))
    paper = cv2.GaussianBlur(paper, (0, 0), 4)
    ink_edge = cv2.dilate((lightness < 194).astype(np.uint8), np.ones((3, 3), np.uint8))
    paper_weight = np.clip((paper.astype(np.float32) - 218) / 27, 0, 1)
    highlight_weight = np.clip((lightness.astype(np.float32) - 200) / 36, 0, 1)
    strength = 0.72 * paper_weight * highlight_weight * (1 - ink_edge)
    return np.rint(samples + (255 - samples) * strength[:, :, None]).astype(np.uint8)


def enhance_scan(samples, figures):
    is_gray = samples.shape[2] == 1
    if is_gray:
        light = samples[:, :, 0]
    else:
        lab = cv2.cvtColor(samples, cv2.COLOR_RGB2LAB)
        light = lab[:, :, 0]

    height, width = light.shape
    small = cv2.resize(light, (max(1, width // 8), max(1, height // 8)), interpolation=cv2.INTER_AREA)
    paper = cv2.morphologyEx(small, cv2.MORPH_CLOSE, np.ones((13, 13), np.uint8))
    paper = cv2.resize(cv2.GaussianBlur(paper, (0, 0), 1.8), (width, height))
    original = light.astype(np.float32)
    # Correct light paper gradually. Dense print and photographic shadows retain their tone.
    correction = np.clip((paper.astype(np.float32) - 165) / 65, 0, 1)
    normalized = original + correction * np.clip(252 - paper.astype(np.float32), 0, 75)
    edges = normalized - cv2.GaussianBlur(normalized, (0, 0), 1.05)
    fade = np.clip((normalized - 191) / 46, 0, 1)
    reading = 255 - (1.28 - 0.62 * fade) * (255 - normalized) + np.clip(0.65 * edges, -18, 12)

    if figures:
        weight = np.zeros((height, width), dtype=np.uint8)
        for box in figures:
            x0, y0 = max(0, math.floor(box.x0) - 8), max(0, math.floor(box.y0) - 8)
            x1, y1 = min(width, math.ceil(box.x1) + 8), min(height, math.ceil(box.y1) + 8)
            if x0 < x1 and y0 < y1:
                weight[y0:y1, x0:x1] = 255
        blend = cv2.GaussianBlur(weight, (0, 0), 3).astype(np.float32) / 255
        graphics = (original + 0.38 * (normalized - original) +
                    0.23 * fade * (255 - normalized) + np.clip(0.38 * edges, -11, 9))
        reading += blend * (graphics - reading)

    light = np.clip(reading, 0, 255).astype(np.uint8)
    if is_gray:
        return light
    lab[:, :, 0] = light
    return cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)


def improve_page_scan(page, shown_images, shared_images, figures):
    visible = [image for image in shown_images if image["width"] > 32 and image["height"] > 32]
    if len(visible) != 1:
        return False
    image = visible[0]
    xref = image["xref"]
    doc = page.parent
    if (not xref or xref in shared_images or
            any(doc.xref_get_key(xref, key)[0] != "null" for key in ("Mask", "SMask", "ImageMask"))):
        return False
    coverage = (pymupdf.Rect(image["bbox"]) * page.rotation_matrix) & page.rect
    if coverage.get_area() < 0.90 * page.rect.get_area():
        return False
    pixmap = pymupdf.Pixmap(doc, xref)
    if pixmap.alpha or pixmap.colorspace is None or pixmap.n not in (1, 3):
        return False
    mapping = (page.derotation_matrix * ~pymupdf.Matrix(image["transform"]) *
               pymupdf.Matrix(pixmap.width, pixmap.height))
    regions = [box * mapping for box in figures]
    samples = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(pixmap.height, pixmap.width, pixmap.n)
    improved = enhance_scan(samples, regions)
    if improved.ndim == 3:
        improved = cv2.cvtColor(improved, cv2.COLOR_RGB2BGR)
    ok, png = cv2.imencode(".png", improved)
    if not ok:
        raise ValueError(f"第 {page.number + 1} 页扫描图编码失败")
    page.replace_image(xref, stream=png.tobytes())
    return True
