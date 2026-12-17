"""Hisaab API."""

import os

# Decompression-bomb guard: must be set before OpenCV is first imported.
os.environ.setdefault("OPENCV_IO_MAX_IMAGE_PIXELS", str(50_000_000))
# Tesseract uses OpenMP; we parallelise across zones instead, so keep each process single-threaded.
os.environ.setdefault("OMP_THREAD_LIMIT", "1")
