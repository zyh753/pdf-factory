from io import BytesIO
from functools import lru_cache
import re

import cv2
import numpy as np
import pymupdf as pdf


def gray(page, scale=1):
    pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), colorspace=pdf.csGRAY, alpha=False, annots=False)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)


def ink_bounds(image):
    pts = cv2.findNonZero((image < 155).astype(np.uint8))
    if pts is None:
        return None
    x,y,w,h = cv2.boundingRect(pts)
    return pdf.Rect(x,y,x+w,y+h)


@lru_cache(maxsize=8)
def embedded_font(name):
    return pdf.Font(name)


def text_patch(value, formula, face=None):
    if not value.strip() or len(value) > 512 or any(ord(c)<32 for c in value):
        return None
    if formula:
        import matplotlib
        matplotlib.use("Agg")
        from matplotlib.mathtext import math_to_image
        from matplotlib.font_manager import FontProperties
        if '$' in value or value.count('\\') > 70:
            return None
        stream = BytesIO()
        math_to_image('$'+value+'$', stream, prop=FontProperties(size=26), format="pdf")
        return pdf.open(stream=stream.getvalue(), filetype="pdf")
    font = embedded_font(face or ("china-s" if re.search(r'[^\x20-\x7e]', value) else "tiro"))
    width = font.text_length(value,fontsize=24)
    doc = pdf.open()
    page = doc.new_page(width=max(30,width+16), height=48)
    writer=pdf.TextWriter(page.rect)
    writer.append((5,33),value,font=font,fontsize=24)
    writer.write_text(page)
    doc.subset_fonts()
    return doc


def match_patch(crop, doc):
    """Match ink bounds and check coverage in both directions, including local defects."""
    bounds = ink_bounds(crop)
    if not bounds or len(doc)!=1:
        return None
    image = gray(doc[0])
    clip = ink_bounds(image)
    if not clip or not 0.70 <= clip.width/clip.height / (bounds.width/bounds.height) <= 1.45:
        return None
    x,y,r,b = map(int,bounds)
    a,t,c,d = map(int,clip)
    reference = crop[y:b,x:r] < 155
    candidate = cv2.resize(image[t:d,a:c], (r-x,b-y), interpolation=cv2.INTER_AREA) < 155
    tolerance = min(3,max(1,round(bounds.height*0.055)))
    kernel = np.ones((2*tolerance+1,)*2, np.uint8)
    for left,right in ((reference,candidate),(candidate,reference)):
        missing = left & (cv2.dilate(right.astype(np.uint8),kernel)==0)
        if missing.sum() > 0.065 * left.sum():
            return None
        for mask, ink in zip(np.array_split(missing,max(1,(r-x)//max(1,b-y)),axis=1),
                             np.array_split(left,max(1,(r-x)//max(1,b-y)),axis=1)):
            if mask.sum() > max(2, ink.sum()*0.20):
                return None
    return bounds,clip


def graphic_boxes(image, protected):
    mask = (image < 211).astype(np.uint8)
    for x,y,r,b in protected:
        mask[y:b,x:r]=0
    joined = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((9,13),np.uint8))
    shapes,_ = cv2.findContours(joined,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    for shape in shapes:
        x,y,w,h=cv2.boundingRect(shape)
        if w>=48 and h>=20 and w*h>=2000:
            yield (max(0,x-4),max(0,y-4),min(image.shape[1],x+w+4),min(image.shape[0],y+h+4))


def trace(crop):
    """Trace a small grayscale palette into nested filled paths, verify the rendered result."""
    h,w = crop.shape
    if w*h>5_000_000 or crop.max()<225:
        return None
    smooth = cv2.medianBlur(crop,3)
    hist = np.bincount(smooth.ravel(),minlength=256)
    # Dominant gray levels must explain most pixels. Exclude continuous-tone images.
    remaining = hist.copy()
    palette=[]
    for _ in range(6):
        level=int(remaining.argmax())
        if remaining[level]==0:
            break
        palette.append(level)
        remaining[max(0,level-12):level+13]=0
    screened=False
    if remaining.sum()>crop.size*0.055:
        # Printed cross sections often use halftone dots for a flat material layer.
        # Require long straight boundaries in both axes before removing that screen.
        edges=cv2.Canny(smooth,45,100)
        lines=cv2.HoughLinesP(edges,1,np.pi/180,45,minLineLength=max(25,min(w,h)//7),maxLineGap=4)
        if lines is None:
            return None
        directions=lines.reshape(-1,4)
        dx=np.abs(directions[:,0]-directions[:,2])
        dy=np.abs(directions[:,1]-directions[:,3])
        if (dx>12*(dy+1)).sum()<4 or (dy>12*(dx+1)).sum()<4:
            return None
        screened=True
        smooth=cv2.bilateralFilter(cv2.medianBlur(crop,5),7,24,4)
        hist=np.bincount(smooth.ravel(),minlength=256)
        levels=np.linspace(25,250,6)
        for _ in range(12):
            labels=np.abs(np.arange(256)[:,None]-levels).argmin(axis=1)
            levels=np.array([np.average(np.arange(256)[labels==i],weights=hist[labels==i])
                             if hist[labels==i].sum() else v for i,v in enumerate(levels)])
        palette=[int(v) for i,v in enumerate(levels) if i in (0,len(levels)-1) or hist[labels==i].sum()>crop.size*.055]
    if len(palette)<2:
        return None
    palette.sort(reverse=True)
    if palette[0]<228:
        return None
    xml=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}">',
         f'<rect width="{w}" height="{h}" fill="white"/>']
    points=0
    for upper,level in zip(palette,palette[1:]):
        mask=((smooth if screened else crop)<=(upper+level)//2).astype(np.uint8)
        contours,_=cv2.findContours(cv2.resize(mask,None,fx=2,fy=2,interpolation=cv2.INTER_NEAREST),
                                    cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
        paths=[]
        for cnt in contours:
            if screened and cv2.contourArea(cnt)<18:
                continue
            poly=cv2.approxPolyDP(cnt,2.1 if screened else 0.85,True).reshape(-1,2)
            if len(poly)<3:
                continue
            points+=len(poly)
            if points>9000:
                return None
            paths.append("M"+" ".join(f"{x/2+.25:g},{y/2+.25:g}" for x,y in poly)+"Z")
        if paths:
            xml.append(f'<path fill-rule="evenodd" fill="rgb({level},{level},{level})" d="{" ".join(paths)}"/>')
    if not points:
        return None
    with pdf.open(stream=("".join(xml)+"</svg>").encode(),filetype="svg") as svg:
        doc=pdf.open(stream=svg.convert_to_pdf(),filetype="pdf")
    candidate=gray(doc[0])
    difference=cv2.absdiff(crop,candidate)
    # Weight ink so a large white margin cannot hide damage to a drawing.
    ink=(crop<204)|(candidate<204)
    if not ink.any() or difference[ink].mean()>30 or (difference[ink]>100).mean()>0.09:
        doc.close()
        return None
    threshold=(palette[-1]+palette[-2])//2 if screened else 140
    original=((smooth if screened else crop)<threshold).astype(np.uint8)
    rendered=(candidate<threshold).astype(np.uint8)
    for left,right in ((original,rendered),(rendered,original)):
        if (left & (cv2.dilate(right,np.ones((3,3),np.uint8))==0)).sum()>max(2,left.sum()*0.003):
            doc.close()
            return None
    return doc
