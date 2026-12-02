"""Build an invisible text layer on the original scanned pages with RapidOCR."""
import argparse
import os
import sys
from pathlib import Path

import numpy as np
import pymupdf

sys.path.insert(0, str(Path(__file__).absolute().parent.parent))
from recognition import load_ocr


def searchable(source, destination):
    engine = load_ocr(print)
    with pymupdf.open(source) as doc:
        for page in doc:
            native = [pymupdf.Rect(word[:4]) for word in page.get_text("words")]
            pix = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False)
            pixels = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
            rows, _ = engine(pixels[:, :, ::-1].copy())
            for points, text, score in rows or []:
                rect = pymupdf.Rect(*(np.min(points,axis=0)/2), *(np.max(points,axis=0)/2))
                rect = rect * page.derotation_matrix
                if not rect or any(rect.intersects(r) for r in native) or not text.strip():
                    continue
                size = min(rect.height*0.8, rect.width/max(0.1,pymupdf.get_text_length(text,fontname="china-s",fontsize=1)))
                page.insert_text((rect.x0,rect.y0+size),text,fontsize=size,fontname="china-s",render_mode=3)
        temp = destination.with_suffix(".pending.pdf")
        doc.save(temp,garbage=4,deflate=True)
    os.replace(temp,destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source",type=Path)
    parser.add_argument("destination",type=Path)
    args = parser.parse_args()
    searchable(args.source,args.destination)
