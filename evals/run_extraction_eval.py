"""Extraction eval: per-field exact-match accuracy of the extractor against labelled bills.

Golden set layout:
    evals/golden/labels/<id>.json   Bill JSON (hand-verified)
    evals/golden/images/<id>.jpg    photo (git-ignored; never commit real bills)

Usage (from apps/api, with its venv active):
    python ../../evals/run_extraction_eval.py                       # fixture extractor
    python ../../evals/run_extraction_eval.py --extractor litellm   # real model, needs keys
    python ../../evals/run_extraction_eval.py --threshold 0.95      # CI gate
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "apps" / "api"))

from app.llm.extractor import FixtureExtractor, LiteLLMExtractor  # noqa: E402
from app.llm.usage import UsageMeter  # noqa: E402
from app.schemas.bill import Bill  # noqa: E402

FIELDS = [
    "disco",
    "tariff_code",
    "is_protected",
    "reading_date_previous",
    "reading_date_present",
    "previous_reading",
    "present_reading",
    "units_billed",
    "total_payable",
]


def compare(pred: Bill, gold: Bill) -> dict[str, bool]:
    p, g = pred.model_dump(mode="json"), gold.model_dump(mode="json")
    out = {f: p.get(f) == g.get(f) for f in FIELDS}
    out["charges"] = sorted((c["code"], c["amount"]) for c in p["charges"]) == sorted(
        (c["code"], c["amount"]) for c in g["charges"]
    )
    out["history"] = p["history"] == g["history"]
    return out


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--extractor", choices=["fixture", "litellm"], default="fixture")
    ap.add_argument("--model", default="gemini/gemini-2.5-flash")
    ap.add_argument("--threshold", type=float, default=0.0)
    args = ap.parse_args()

    labels = sorted((ROOT / "golden" / "labels").glob("*.json"))
    if not labels:
        print("no golden labels found")
        return 1

    extractor = FixtureExtractor() if args.extractor == "fixture" else LiteLLMExtractor(args.model)
    usage = UsageMeter()
    per_field: dict[str, list[bool]] = defaultdict(list)
    for path in labels:
        gold = Bill.model_validate_json(path.read_text(encoding="utf-8"))
        image = next((ROOT / "golden" / "images").glob(f"{path.stem}.*"), None)
        pred = await extractor.extract(
            ocr_text=None,
            image=image.read_bytes() if image else None,
            pii_terms=[],
            usage=usage,
        )
        for field, ok in compare(pred, gold).items():
            per_field[field].append(ok)

    print(f"{'field':<24}accuracy   (n={len(labels)})")
    scores = {}
    for field, oks in per_field.items():
        scores[field] = sum(oks) / len(oks)
        print(f"{field:<24}{scores[field]:.3f}")
    overall = sum(scores.values()) / len(scores)
    print(f"{'OVERALL':<24}{overall:.3f}")
    print(f"{'LLM COST (USD)':<24}{usage.cost_usd:.4f}")
    (ROOT / "last_extraction_eval.json").write_text(json.dumps(scores, indent=2))

    if overall < args.threshold:
        print(f"FAIL: overall {overall:.3f} < threshold {args.threshold}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
