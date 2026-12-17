"""Zonal OCR with Tesseract, returning text + confidence per field.

Each pytesseract call is a separate process, so zones run concurrently in a thread pool
(threads just wait on subprocesses; OMP_THREAD_LIMIT=1 avoids CPU oversubscription).
"""

from __future__ import annotations

import shutil
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np

from app.ocr.templates import BillTemplate, Zone


class OcrUnavailable(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class FieldOcr:
    name: str
    text: str
    confidence: float  # 0-100
    pii: bool


@dataclass(frozen=True, slots=True)
class OcrResult:
    template: str
    fields: dict[str, FieldOcr]

    def text_for_llm(self) -> str:
        """Non-PII fields only, labelled. PII zones never leave the server."""
        return "\n".join(
            f"{f.name}: {f.text}" for f in self.fields.values() if not f.pii and f.text
        )

    def confidences(self) -> dict[str, float]:
        return {n: f.confidence for n, f in self.fields.items() if not f.pii}

    def pii_terms(self) -> list[str]:
        return [f.text for f in self.fields.values() if f.pii and f.text]


def tesseract_available(cmd: str | None = None) -> bool:
    return bool(cmd and shutil.which(cmd)) or shutil.which("tesseract") is not None


def crop(img: np.ndarray, z: Zone) -> np.ndarray:
    h, w = img.shape[:2]
    return img[int(z.y * h) : int((z.y + z.h) * h), int(z.x * w) : int((z.x + z.w) * w)]


def ocr_zone(img: np.ndarray, z: Zone) -> FieldOcr:
    import pytesseract

    config = f"--psm {z.psm}"
    if z.whitelist:
        config += f" -c tessedit_char_whitelist={z.whitelist!r}"
    data = pytesseract.image_to_data(
        crop(img, z), config=config, output_type=pytesseract.Output.DICT
    )
    words = [(t, float(c)) for t, c in zip(data["text"], data["conf"], strict=False) if t.strip()]
    text = " ".join(t for t, _ in words)
    conf = sum(c for _, c in words) / len(words) if words else 0.0
    return FieldOcr(z.name, text, conf, z.pii)


def run_zonal_ocr(
    img: np.ndarray, template: BillTemplate, *, tesseract_cmd: str | None = None, workers: int = 4
) -> OcrResult:
    if not tesseract_available(tesseract_cmd):
        raise OcrUnavailable("tesseract binary not found; install it or set HISAAB_TESSERACT_CMD")
    if tesseract_cmd:
        import pytesseract

        pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ocr") as pool:
        results = list(pool.map(lambda z: ocr_zone(img, z), template.zones))
    return OcrResult(
        template=f"{template.disco}:{template.version}", fields={r.name: r for r in results}
    )
