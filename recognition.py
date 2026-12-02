import ctypes as ct
from pathlib import Path
import uuid
from unittest.mock import patch
from dataclasses import dataclass

import cv2
import numpy as np
import onnxruntime as ort
from rapidocr_onnxruntime import RapidOCR
from rapidocr_onnxruntime.ch_ppocr_v3_det import TextDetector
from rapidocr_onnxruntime.ch_ppocr_v2_cls import TextClassifier
from rapidocr_onnxruntime.ch_ppocr_v3_rec import TextRecognizer

from paper import paper_contrast
from graphics import graphic_boxes

MODEL_PATH=Path(__file__).resolve().parent/"models"/"ch_PP-OCRv5_rec_mobile.onnx"


def normalize_ink(image):
    _, contrast=paper_contrast(image)
    strength=np.clip((contrast.astype(np.int16)-10)*2,0,255).astype(np.uint8)
    return 255-strength


def overlap(a,b):
    a,b=np.asarray(a),np.asarray(b)
    top_left=np.maximum(a.min(axis=0),b.min(axis=0))
    bottom_right=np.minimum(a.max(axis=0),b.max(axis=0))
    area=np.prod(np.maximum(bottom_right-top_left,0))
    return area/max(1,min(np.prod(np.ptp(a,axis=0)),np.prod(np.ptp(b,axis=0))))


class TextbookOCR(RapidOCR):
    @staticmethod
    def init_module(module_name,class_name):
        return {"TextDetector":TextDetector, "TextClassifier":TextClassifier,
                "TextRecognizer":TextRecognizer}[class_name]


@dataclass(frozen=True)
class TextRegion:
    polygon: np.ndarray
    box: tuple


@dataclass(frozen=True)
class PageLayout:
    text: list
    pictures: list


def detect_page_layout(engine,image,native=()):
    """Find text coordinates and picture regions before running character recognition."""
    h,w=image.shape
    small=cv2.resize(image,(max(1,w//2),max(1,h//2)),interpolation=cv2.INTER_AREA)
    joined=cv2.morphologyEx((small<155).astype(np.uint8),cv2.MORPH_CLOSE,np.ones((1,9),np.uint8))
    segments=cv2.HoughLinesP(joined,1,np.pi/360,50,minLineLength=max(45,w//22),maxLineGap=6)
    angle=0
    if segments is not None:
        lines=segments.reshape(-1,4)
        angles=np.degrees(np.arctan2(lines[:,3]-lines[:,1],lines[:,2]-lines[:,0]))
        near=angles[np.abs(angles)<7]
        if len(near)>=6:
            median=float(np.median(near))
            if abs(median)>.45 and np.median(np.abs(near-median))<.65:
                angle=median
    view=image
    if angle:
        matrix=cv2.getRotationMatrix2D((w/2,h/2),angle,1)
        view=cv2.warpAffine(image,matrix,(w,h),borderValue=255)
    polygons,_=engine.text_detector(cv2.cvtColor(view,cv2.COLOR_GRAY2BGR))
    polygons=list(polygons) if polygons is not None else []
    if angle and polygons:
        inverse=cv2.invertAffineTransform(matrix)
        polygons=list(cv2.transform(np.asarray(polygons,dtype=np.float32),inverse))
    normalized=normalize_ink(image)
    for start in range(0,h,780):
        top=max(0,start-105)
        tile=normalized[top:min(h,start+885)]
        if tile.shape[0]<24 or np.count_nonzero(tile<165)<120:
            continue
        extra,_=engine.text_detector(cv2.cvtColor(tile,cv2.COLOR_GRAY2BGR))
        for poly in extra if extra is not None else ():
            points=np.asarray(poly,dtype=np.float32)+np.float32([0,top])
            center=points[:,1].mean()
            if not start<=center<start+780:
                continue
            hits=[i for i,old in enumerate(polygons) if overlap(old,points)>.55]
            if not hits:
                polygons.append(points)
            elif len(hits)==1:
                i=hits[0]
                old=polygons[i]
                if np.ptp(points[:,0])>=np.ptp(old[:,0])*1.12 and np.ptp(points[:,1])<=np.ptp(old[:,1])*1.25:
                    polygons[i]=points
    residual=image.copy()
    for poly in polygons:
        points=np.asarray(poly).astype(int)
        left,top=points.min(axis=0)
        right,bottom=points.max(axis=0)
        residual[max(0,top-1):bottom+2,max(0,left-1):right+2]=255
    for start in range(0,h,700):
        top=max(0,start-50)
        tile=residual[top:min(h,start+750)]
        if tile.shape[0]<24 or np.count_nonzero(tile<165)<120:
            continue
        extra,_=engine.text_detector(cv2.cvtColor(tile,cv2.COLOR_GRAY2BGR))
        for poly in extra if extra is not None else ():
            points=np.asarray(poly,dtype=np.float32)+np.float32([0,top])
            if start<=points[:,1].mean()<start+700 and not any(overlap(old,points)>.55 for old in polygons):
                polygons.append(points)
    text=[]
    for poly in polygons:
        padding=max(3,round(np.ptp(poly[:,1])*.12))
        x,y=np.maximum(np.floor(poly.min(axis=0)).astype(int)-padding,0)
        r,b=np.minimum(np.ceil(poly.max(axis=0)).astype(int)+padding+1,(w,h))
        if r-x<4 or b-y<4 or np.any(np.linalg.norm(np.roll(poly,1,axis=0)-poly,axis=1)<2):
            continue
        crop=image[y:b,x:r]
        paper=float(np.percentile(crop,85))
        ink=crop<min(205,paper-37)
        density=ink.mean()
        if not .027<=density<=.64:
            continue
        # Sparse marks confined to a small part of a wide box are usually figure strokes
        # or print showing through from the other side, not the line the detector proposed.
        horizontal_coverage=(ink.sum(axis=0)>=max(1,(b-y)*.045)).mean()
        if horizontal_coverage<.22 and r-x>3*(b-y):
            continue
        text.append(TextRegion(np.asarray(poly,dtype=np.float32),(int(x),int(y),int(r),int(b))))
    pictures=list(graphic_boxes(image, [*native,*(region.box for region in text)]))
    # A large continuous-tone image can produce spurious text boxes from its texture.
    # Confine suppression to deeply interior candidates, leaving captions and edge labels available.
    photographs=[]
    for x,y,r,b in pictures:
        crop=image[y:b,x:r]
        hist=np.histogram(crop,bins=8,range=(0,256))[0]
        if min(crop.shape)>=70 and np.count_nonzero(hist[1:-1]>crop.size*.045)>=5:
            photographs.append((x+4,y+4,r-4,b-4))
    text=[region for region in text if not any(
        x<=region.box[0] and y<=region.box[1] and r>=region.box[2] and b>=region.box[3]
        for x,y,r,b in photographs)]
    return PageLayout(text,pictures)


def recognize_text_regions(engine,image,regions):
    if not regions:
        return []
    view=cv2.cvtColor(image,cv2.COLOR_GRAY2BGR)
    crops=engine.get_crop_img_list(view,[region.polygon for region in regions])
    crops,_,_=engine.text_cls(crops)
    results,_=engine.text_recognizer(crops)
    return [(region.box,value,float(score)) for region,(value,score) in zip(regions,results)]


def nvidia_adapter():
    """DirectML device_id uses IDXGIFactory::EnumAdapters ordering."""
    ptr, uint = ct.c_void_p, ct.c_uint

    class Desc(ct.Structure):
        _fields_ = [("name", ct.c_wchar * 128), ("vendor", uint), ("device", uint),
                    ("subsystem", uint), ("revision", uint), ("vram", ct.c_size_t),
                    ("system", ct.c_size_t), ("shared", ct.c_size_t), ("luid", ct.c_byte*8)]

    def method(obj, slot, ret, *args):
        table = ct.cast(obj, ct.POINTER(ct.POINTER(ptr))).contents
        return ct.WINFUNCTYPE(ret, ptr, *args)(table[slot])

    factory = ptr()
    iid = uuid.UUID("7b7166ec-21c7-44ae-b21a-c9ae321ae369").bytes_le
    if ct.windll.dxgi.CreateDXGIFactory(iid, ct.byref(factory)) != 0:
        raise RuntimeError("无法读取 DXGI 设备")
    try:
        for index in range(32):
            adapter = ptr()
            if method(factory, 7, ct.c_long, uint, ct.POINTER(ptr))(factory, index, ct.byref(adapter)) != 0:
                break
            try:
                desc = Desc()
                hr = method(adapter, 8, ct.c_long, ct.POINTER(Desc))(adapter, ct.byref(desc))
                if hr == 0 and desc.vendor == 0x10de:
                    return index, desc.name, desc.vram
            finally:
                method(adapter, 2, uint)(adapter)
    finally:
        method(factory, 2, uint)(factory)
    return None


def load_ocr(log, cpu=False):
    adapter = None if cpu else nvidia_adapter()
    gpu = adapter and "DmlExecutionProvider" in ort.get_available_providers()
    providers = [("DmlExecutionProvider", {"device_id": str(adapter[0])})] if gpu else []
    providers.append("CPUExecutionProvider")

    def create(path, sess_options, **kwargs):
        sess_options.enable_mem_pattern = False
        sess_options.intra_op_num_threads = 4
        session = ort.InferenceSession(path, sess_options=sess_options, providers=providers)
        if gpu and session.get_providers()[0] != "DmlExecutionProvider":
            raise RuntimeError("DirectML 初始化失败")
        return session

    try:
        with patch("rapidocr_onnxruntime.utils.InferenceSession", create):
            engine=TextbookOCR()
            engine.second_recognizer=None
            if MODEL_PATH.is_file():
                engine.second_recognizer=TextRecognizer({
                    "model_path":str(MODEL_PATH),"use_cuda":False,
                    "rec_img_shape":[3,48,320],"rec_batch_num":6,
                })
    except Exception:
        if not gpu:
            raise
        log("显卡初始化失败，切换 CPU")
        return load_ocr(log, cpu=True)
    log(f"OCR · {adapter[1]} · {adapter[2]/2**30:.1f} GiB · DirectML" if gpu else "OCR · CPU")
    log("文字识别 · PP-OCRv3 + PP-OCRv5 补读" if engine.second_recognizer else "文字识别 · PP-OCRv3")
    return engine
