"""Upload hygiene: sniff the real format, cap pixels, re-encode.

Re-encoding strips EXIF metadata, including the GPS location that phone photos carry,
and normalises every upload to a bounded-size JPEG before anything else touches it.
"""

from __future__ import annotations

import cv2
import numpy as np

_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\xff\xd8\xff", "jpeg"),
    (b"\x89PNG\r\n\x1a\n", "png"),
)


class InvalidImage(ValueError):
    pass


def sniff_format(data: bytes) -> str | None:
    """Identify the format from magic bytes; never trust the client's Content-Type."""
    for sig, fmt in _SIGNATURES:
        if data.startswith(sig):
            return fmt
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def decode(data: bytes, flags: int = cv2.IMREAD_COLOR) -> np.ndarray:
    # IMREAD_COLOR honours EXIF orientation, so sideways phone photos come out upright.
    img = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), flags)
    if img is None:
        raise InvalidImage("the file could not be decoded as an image")
    return img


def fit_long_edge(img: np.ndarray, max_edge: int) -> np.ndarray:
    h, w = img.shape[:2]
    scale = max_edge / max(h, w)
    if scale >= 1:
        return img
    return cv2.resize(img, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)


def encode(img: np.ndarray, ext: str = ".jpg", quality: int = 90) -> bytes:
    params = [cv2.IMWRITE_JPEG_QUALITY, quality] if ext == ".jpg" else []
    ok, buf = cv2.imencode(ext, img, params)
    if not ok:
        raise InvalidImage("could not encode image")
    return buf.tobytes()


def normalize_upload(data: bytes, *, max_megapixels: int, max_edge: int) -> bytes:
    if sniff_format(data) is None:
        raise InvalidImage("only JPEG, PNG or WebP photos are supported")
    img = decode(data)
    h, w = img.shape[:2]
    if h * w > max_megapixels * 1_000_000:
        raise InvalidImage(f"image is larger than {max_megapixels} megapixels")
    return encode(fit_long_edge(img, max_edge))
