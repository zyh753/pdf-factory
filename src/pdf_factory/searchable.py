"""Local OCR of scanned pages, preserving the source page graphics."""
import ctypes as ct
import os
from pathlib import Path
from uuid import UUID, uuid4

import numpy as np
import pymupdf


def nvidia_adapter():
    """Find the DXGI index that DirectML expects for a discrete NVIDIA GPU."""
    pointer, uint = ct.c_void_p, ct.c_uint

    class Description(ct.Structure):
        _fields_ = [
            ("name", ct.c_wchar * 128), ("vendor", uint), ("device", uint),
            ("subsystem", uint), ("revision", uint), ("vram", ct.c_size_t),
            ("system", ct.c_size_t), ("shared", ct.c_size_t), ("luid", ct.c_byte * 8),
        ]

    def method(object_pointer, slot, returns, *parameters):
        table = ct.cast(object_pointer, ct.POINTER(ct.POINTER(pointer))).contents
        return ct.WINFUNCTYPE(returns, pointer, *parameters)(table[slot])

    factory = pointer()
    iid = UUID("7b7166ec-21c7-44ae-b21a-c9ae321ae369").bytes_le
    if ct.windll.dxgi.CreateDXGIFactory(iid, ct.byref(factory)) != 0:
        return None
    try:
        index = 0
        while True:
            adapter = pointer()
            if method(factory, 7, ct.c_long, uint, ct.POINTER(pointer))(factory, index, ct.byref(adapter)):
                return None
            try:
                desc = Description()
                if not method(adapter, 8, ct.c_long, ct.POINTER(Description))(adapter, ct.byref(desc)):
                    if desc.vendor == 0x10DE:
                        return index, desc.name
            finally:
                method(adapter, 2, uint)(adapter)
            index += 1
    finally:
        method(factory, 2, uint)(factory)


def load_ocr():
    import onnxruntime
    import rapidocr
    from omegaconf import flag_override
    from rapidocr import RapidOCR

    base = {"EngineConfig.onnxruntime.intra_op_num_threads": 4}
    directml = "DmlExecutionProvider"
    if directml in onnxruntime.get_available_providers():
        try:
            adapter = nvidia_adapter()
            device, label = adapter if adapter else (0, "默认显卡")
            options = onnxruntime.SessionOptions()
            options.enable_mem_pattern = False
            options.intra_op_num_threads = 4
            options.log_severity_level = 3
            providers = [(directml, {"device_id": str(device)}), "CPUExecutionProvider"]
            models = Path(rapidocr.__file__).with_name("models")
            engine = RapidOCR(params=base)
            # RapidOCR's default PP-OCR model files are bundled in the locked wheel.
            for stage, name in (
                ("Det", "PP-OCRv6_det_small.onnx"),
                ("Cls", "ch_ppocr_mobile_v2.0_cls_mobile.onnx"),
                ("Rec", "PP-OCRv6_rec_small.onnx"),
            ):
                session = onnxruntime.InferenceSession(
                    str(models / name), sess_options=options, providers=providers
                )
                if session.get_providers()[0] != directml:
                    raise RuntimeError("DirectML was not selected")
                with flag_override(engine.cfg[stage], "allow_objects", True):
                    engine.cfg[stage].session = session
        except (OSError, RuntimeError, ValueError, TypeError) as error:
            print(f"DirectML 初始化失败，切换 CPU（{type(error).__name__}）", flush=True)
        else:
            print(f"RapidOCR · {label}（DirectML）", flush=True)
            return engine
    print("RapidOCR · CPU", flush=True)
    return RapidOCR(params=base)


def searchable(source, destination):
    engine = load_ocr()
    temporary = destination.with_name(f".{destination.stem}-{uuid4().hex}.pdf")
    try:
        with pymupdf.open(source) as document:
            for page in document:
                native = [pymupdf.Rect(word[:4]) for word in page.get_text("words")]
                pix = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False)
                pixels = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
                result = engine(pixels[:, :, ::-1].copy())
                if result.boxes is None or result.txts is None:
                    continue
                for points, text in zip(result.boxes, result.txts, strict=True):
                    left, top = map(float, np.min(points, axis=0) / 2)
                    right, bottom = map(float, np.max(points, axis=0) / 2)
                    rect = pymupdf.Rect(left, top, right, bottom) * page.derotation_matrix
                    if not rect or any(rect.intersects(word) for word in native) or not text.strip():
                        continue
                    width = pymupdf.get_text_length(text, fontname="china-s", fontsize=1)
                    size = min((bottom - top) * 0.8, (right - left) / max(0.1, width))
                    point = ((pymupdf.Point(left, top + size)) * page.derotation_matrix)
                    page.insert_text(point, text, fontsize=size, fontname="china-s",
                                     render_mode=3, rotate=page.rotation)
            document.save(temporary, garbage=4, deflate=True)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
