"""扫描件 PDF OCR：PyMuPDF 渲染页面为图片 → RapidOCR（离线中文模型）识别。

纯 pip 依赖，无需外部 tesseract 可执行文件；模型随 rapidocr_onnxruntime 打包。
引擎惰性单例加载，首次调用稍慢，之后复用。
"""

from __future__ import annotations

import threading

_ENGINE = None
_LOCK = threading.Lock()


def available() -> bool:
    try:
        import pymupdf  # noqa: F401
        import rapidocr_onnxruntime  # noqa: F401

        return True
    except Exception:  # noqa: BLE001
        return False


def _get_engine():
    global _ENGINE
    if _ENGINE is None:
        with _LOCK:
            if _ENGINE is None:
                from rapidocr_onnxruntime import RapidOCR

                _ENGINE = RapidOCR()
    return _ENGINE


def _open_pdf(data: bytes):
    import pymupdf

    return pymupdf.open(stream=data, filetype="pdf")


def ocr_pdf(data: bytes, dpi: int = 200) -> str:
    """对整份 PDF 逐页渲染 + OCR，返回拼接文本。"""
    import numpy as np

    engine = _get_engine()
    doc = _open_pdf(data)
    texts: list[str] = []
    try:
        for page in doc:
            pix = page.get_pixmap(dpi=dpi)
            img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
            if pix.n == 4:
                img = img[:, :, :3]
            bgr = img[:, :, ::-1].copy()
            result, _ = engine(bgr)
            if result:
                texts.append("\n".join(str(item[1]) for item in result))
    finally:
        doc.close()
    return "\n".join(texts).strip()