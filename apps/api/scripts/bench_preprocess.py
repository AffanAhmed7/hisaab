"""Benchmark: v0 preprocessor (fastNlMeans + adaptive threshold at full res) vs current.

Synthesises a 12 MP phone photo of a rotated bill with a lighting gradient, then times both.
Run: python scripts/bench_preprocess.py
"""

from __future__ import annotations

import statistics
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _preprocess_v0 as v0

from app.ocr.preprocess import encode_png, preprocess


def synth_photo(w: int = 4000, h: int = 3000) -> bytes:
    canvas = np.full((h, w, 3), 50, np.uint8)
    page = np.full((2800, 2000, 3), 240, np.uint8)
    for i in range(40):
        cv2.putText(
            page,
            f"UNITS BILLED 2{i:02d}  RS 10,722.58",
            (80, 120 + i * 65),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.6,
            (20, 20, 20),
            3,
        )
    src = np.array([[0, 0], [1999, 0], [1999, 2799], [0, 2799]], np.float32)
    dst = np.array([[900, 150], [3100, 260], [3000, 2850], [800, 2750]], np.float32)
    m = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(page, m, (w, h))
    mask = cv2.warpPerspective(np.full(page.shape[:2], 255, np.uint8), m, (w, h))
    canvas[mask > 0] = warped[mask > 0]
    shade = np.tile(np.linspace(0.55, 1.0, w, dtype=np.float32), (h, 1))[..., None]
    return encode_png((canvas * shade).astype(np.uint8))


def bench(fn, data: bytes, runs: int = 3) -> float:
    times = []
    for _ in range(runs):
        t = time.perf_counter()
        fn(data)
        times.append(time.perf_counter() - t)
    return statistics.median(times)


if __name__ == "__main__":
    photo = synth_photo()
    old = bench(v0.preprocess, photo)
    new = bench(preprocess, photo)
    print(f"v0      : {old * 1000:8.0f} ms")
    print(f"current : {new * 1000:8.0f} ms   ({old / new:.1f}x faster)")
    r = preprocess(photo)
    print(f"page found: {r.page_found}, output {r.image.shape[1]}x{r.image.shape[0]}")
