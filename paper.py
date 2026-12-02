"""A transparent white plate over paper pixels keeps source ink at its native resolution."""
from io import BytesIO

import cv2
import numpy as np
from PIL import Image
import pymupdf as pdf


def paper_contrast(gray):
    h,w=gray.shape
    # Closing on a reduced view estimates local illumination across lines of type.
    small=cv2.resize(gray,(max(1,w//4),max(1,h//4)),interpolation=cv2.INTER_AREA)
    field=cv2.morphologyEx(small,cv2.MORPH_CLOSE,np.ones((15,15),np.uint8))
    field=cv2.resize(field,(w,h),interpolation=cv2.INTER_LINEAR)
    return field,cv2.subtract(field,gray)


def paper_mask(rgb, lines, native):
    gray=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    h,w=gray.shape
    field,contrast=paper_contrast(gray)
    # Detect illustrations on a paper-normalized image, including pale line drawings.
    structure=(contrast>24).astype(np.uint8)
    _,labels,components,_=cv2.connectedComponentsWithStats(structure)
    substantial=components[:,cv2.CC_STAT_AREA]>=max(8,round(h*w*.000003))
    substantial[0]=False
    structure=substantial[labels].astype(np.uint8)
    for x,y,r,b in lines:
        structure[max(0,y):b,max(0,x):r]=0
    joined=cv2.morphologyEx(structure,cv2.MORPH_CLOSE,np.ones((7,11),np.uint8))
    contours,_=cv2.findContours(joined,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    keep=np.zeros_like(gray)
    for contour in contours:
        x,y,bw,bh=cv2.boundingRect(contour)
        area=bw*bh
        if bw>=32 and bh>=18 and area>=1200 and np.count_nonzero(structure[y:y+bh,x:x+bw])>=area*.025:
            cv2.rectangle(keep,(x-2,y-2),(x+bw+2,y+bh+2),255,-1)
    for x,y,r,b in native:
        cv2.rectangle(keep,(x,y),(r,b),255,-1)
    borders=np.concatenate((rgb[0],rgb[-1],rgb[:,0],rgb[:,-1]))
    tint=np.median(borders.astype(np.int16)-borders[:,1:2],axis=0)
    colored=np.zeros_like(gray,dtype=bool)
    for c in (0,2):
        colored |= np.abs(rgb[:,:,c].astype(np.int16)-rgb[:,:,1]-tint[c])>18
    strong=((contrast>=38)|(gray<np.minimum(field.astype(np.int16)-20,168))).astype(np.uint8)
    _,labels,components,_=cv2.connectedComponentsWithStats(strong)
    width=components[:,cv2.CC_STAT_WIDTH]
    height=components[:,cv2.CC_STAT_HEIGHT]
    area=components[:,cv2.CC_STAT_AREA]
    print_scale=max(1.,max(h,w)/2300)
    strokes=(area>=max(5,round(8*print_scale**2))) | ((np.maximum(width,height)>=max(4,round(5*print_scale))) & (area>=3))
    strokes[0]=False
    ink=strokes[labels].astype(np.uint8)
    # Permit smaller punctuation and pale strokes inside detected text.
    text=np.zeros_like(gray)
    for x,y,r,b in lines:
        text[max(0,y):b,max(0,x):r]=1
    punctuation=(text & (contrast>=27)).astype(np.uint8)
    _, labels, components, _=cv2.connectedComponentsWithStats(punctuation)
    supported=components[:,cv2.CC_STAT_AREA]>=max(3,round(4*print_scale**2))
    supported[0]=False
    ink|=supported[labels]
    ink|=colored
    ink=cv2.dilate(ink,np.ones((3,3),np.uint8)) & ((contrast>=15)|colored)
    return (ink==0)&(keep==0)&(field>=145)


def whiten(out,rgb,lines,native,scale):
    mask=paper_mask(rgb,lines,native)
    if not (mask & (rgb.min(axis=2)<254)).any():
        return
    # Indexed PNG with transparent index zero; compression is especially effective on text pages.
    plate=Image.fromarray(mask.astype(np.uint8)).convert("P")
    plate.putpalette([0,0,0,255,255,255]+[0]*762)
    stream=BytesIO()
    plate.save(stream,format="PNG",transparency=0,bits=1)
    h,w=mask.shape
    out.insert_image(pdf.Rect(0,0,w/scale,h/scale),stream=stream.getvalue(),overlay=False)
