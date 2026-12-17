import struct

import cv2
import numpy as np
import pytest

from app.ocr.images import InvalidImage, normalize_upload, sniff_format
from app.ocr.preprocess import encode_png, order_corners, preprocess


def _jpeg(w: int = 640, h: int = 480) -> bytes:
    img = np.full((h, w, 3), 200, np.uint8)
    cv2.putText(img, "HISAAB", (40, 200), cv2.FONT_HERSHEY_SIMPLEX, 3, (0, 0, 0), 5)
    return cv2.imencode(".jpg", img)[1].tobytes()


def _with_exif(jpeg: bytes) -> bytes:
    payload = b"Exif\x00\x00" + b"GPS-LAT=31.5204;GPS-LON=74.3587" + b"\x00" * 16
    app1 = b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload
    return jpeg[:2] + app1 + jpeg[2:]  # insert right after SOI


def test_sniffs_real_format_not_extension():
    assert sniff_format(_jpeg()) == "jpeg"
    assert sniff_format(encode_png(np.zeros((4, 4), np.uint8))) == "png"
    assert sniff_format(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "webp"
    assert sniff_format(b"%PDF-1.7") is None


def test_normalize_strips_exif_gps():
    dirty = _with_exif(_jpeg())
    assert b"GPS-LAT" in dirty
    clean = normalize_upload(dirty, max_megapixels=40, max_edge=3000)
    assert b"GPS-LAT" not in clean and b"Exif" not in clean


def test_normalize_downscales_to_max_edge():
    out = cv2.imdecode(
        np.frombuffer(
            normalize_upload(_jpeg(4000, 3000), max_megapixels=40, max_edge=1000), np.uint8
        ),
        1,
    )
    assert max(out.shape[:2]) == 1000


@pytest.mark.parametrize("data", [b"not an image", b"\xff\xd8\xff" + b"\x00" * 50])
def test_rejects_non_images(data):
    with pytest.raises(InvalidImage):
        normalize_upload(data, max_megapixels=40, max_edge=3000)


def test_rejects_too_many_pixels():
    with pytest.raises(InvalidImage, match="megapixels"):
        normalize_upload(_jpeg(2000, 1000), max_megapixels=1, max_edge=3000)


# ------------------------------------------------------------------ preprocessing
def _photo_of_rotated_page() -> bytes:
    canvas = np.full((900, 700, 3), 40, np.uint8)
    page = np.full((560, 400, 3), 245, np.uint8)
    for i in range(8):
        cv2.putText(
            page, f"UNITS 2{i}3", (30, 60 + i * 60), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 0), 2
        )
    src = np.array([[0, 0], [399, 0], [399, 559], [0, 559]], np.float32)
    dst = np.array([[180, 120], [560, 190], [500, 760], [110, 690]], np.float32)
    m = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(page, m, (700, 900))
    mask = cv2.warpPerspective(np.full((560, 400), 255, np.uint8), m, (700, 900))
    canvas[mask > 0] = warped[mask > 0]
    return encode_png(canvas)


def test_finds_page_and_produces_binary_portrait_image():
    res = preprocess(_photo_of_rotated_page())
    assert res.page_found
    h, w = res.image.shape
    assert h > w
    assert set(np.unique(res.image)) <= {0, 255}


def test_order_corners():
    tl, tr, br, bl = order_corners(np.array([[10, 90], [90, 90], [10, 10], [90, 10]]))
    assert tuple(tl) == (10, 10) and tuple(br) == (90, 90)
    assert tuple(tr) == (90, 10) and tuple(bl) == (10, 90)


def test_falls_back_to_full_image_when_no_page():
    res = preprocess(encode_png(np.full((300, 200, 3), 128, np.uint8)))
    assert not res.page_found and res.image.shape == (300, 200)
