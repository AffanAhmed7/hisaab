"""OpenCV preprocessing for phone photos of paper bills.

Pipeline (each step chosen for speed on 12 MP phone photos):
1. Detect the page on a <=1000 px proxy (edge detection cost scales with pixels), then map
   the corners back to full resolution.
2. Perspective-warp the full-resolution greyscale image, capped at OCR resolution.
3. Remove uneven lighting/shadows by dividing by a blurred background estimate.
4. Binarise with Otsu on the flattened image (cheap and robust once the lighting is even).

This replaces fastNlMeansDenoising + adaptive threshold, which dominated runtime;
see scripts/bench_preprocess.py for the comparison.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from app.ocr.images import decode, encode, fit_long_edge

DETECT_EDGE = 1000  # proxy size for page detection
OCR_EDGE = 3000  # ~250-300 dpi for an A4 bill, enough for Tesseract


@dataclass(frozen=True, slots=True)
class PreprocessResult:
    image: np.ndarray  # binarised, page-aligned greyscale
    page_found: bool
    corners: np.ndarray | None


def order_corners(pts: np.ndarray) -> np.ndarray:
    """Return corners as top-left, top-right, bottom-right, bottom-left."""
    pts = pts.reshape(4, 2).astype("float32")
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    return np.array(
        [pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]],
        dtype="float32",
    )


def find_page(gray: np.ndarray, min_area_ratio: float = 0.2) -> np.ndarray | None:
    """Find the bill's outline. Runs on a downscaled proxy; returns full-res corners."""
    proxy = fit_long_edge(gray, DETECT_EDGE)
    scale = gray.shape[0] / proxy.shape[0]
    edges = cv2.Canny(cv2.GaussianBlur(proxy, (5, 5), 0), 50, 150)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    min_area = min_area_ratio * proxy.shape[0] * proxy.shape[1]
    for c in sorted(contours, key=cv2.contourArea, reverse=True)[:5]:
        if cv2.contourArea(c) < min_area:
            break
        approx = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
        if len(approx) == 4 and cv2.isContourConvex(approx):
            corners: np.ndarray = order_corners(approx) * scale
            return corners
    return None


def warp(img: np.ndarray, corners: np.ndarray, max_edge: int = OCR_EDGE) -> np.ndarray:
    tl, tr, br, bl = corners
    width = max(np.linalg.norm(br - bl), np.linalg.norm(tr - tl))
    height = max(np.linalg.norm(tr - br), np.linalg.norm(tl - bl))
    scale = min(1.0, max_edge / max(width, height))  # warp straight to target size: one resample
    w, h = int(width * scale), int(height * scale)
    dst = np.array([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]], "float32")
    m = cv2.getPerspectiveTransform(corners.astype("float32"), dst)
    return cv2.warpPerspective(img, m, (w, h), flags=cv2.INTER_AREA)


def flatten_illumination(gray: np.ndarray) -> np.ndarray:
    """Divide out the background (shadows, vignetting) estimated by morphological closing."""
    k = max(15, (min(gray.shape) // 40) | 1)  # odd kernel, scaled to image size
    background = cv2.morphologyEx(
        gray, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (k, k))
    )
    return cv2.divide(gray, background, scale=255)


def binarise(gray: np.ndarray) -> np.ndarray:
    flat = flatten_illumination(gray)
    _, out = cv2.threshold(flat, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return out


def preprocess_array(img: np.ndarray) -> PreprocessResult:
    gray = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    corners = find_page(gray)
    page = warp(gray, corners) if corners is not None else fit_long_edge(gray, OCR_EDGE)
    return PreprocessResult(image=binarise(page), page_found=corners is not None, corners=corners)


def preprocess(data: bytes) -> PreprocessResult:
    return preprocess_array(decode(data))


def encode_png(img: np.ndarray) -> bytes:
    # PNG keeps binarised text lossless; a 1-bit-like image compresses very well.
    return encode(img, ".png")
