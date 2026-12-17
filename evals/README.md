# Evals

Quality gates for Hisaab. The targets come from `docs/DESIGN.md` §14.

| Suite | Script | Status |
|---|---|---|
| Extraction (per-field exact match) | `run_extraction_eval.py` | ✅ runner; golden set = 1 synthetic bill |
| Detection (precision/recall per finding code) | `run_detection_eval.py` | Phase 2 |
| RAG (recall@5, citation faithfulness) | `run_rag_eval.py` | Phase 2 |
| Explanation (LLM-as-judge rubric) | `run_explanation_eval.py` | Phase 3 |

## Golden set rules
- **Never commit real bill photos.** `golden/images/` is git-ignored. Keep the photos in private storage and commit only the redacted JSON labels.
- Each label is a `Bill` JSON, verified by hand against the paper bill.
- Target: 100 real bills (from family and friends, with consent), spread across LESCO, MEPCO, IESCO and KE.

## Synthetic bills (`synthetic/`, Phase 1)
1. Generate internally consistent bill data with Faker and the tariff engine.
2. Render it into an HTML template that mimics each DISCO's layout, then screenshot it with Playwright.
3. Augment the image with perspective warp, blur, shadow, JPEG compression and creases.
4. The labels are exact by construction, so you can measure OCR CER and extraction accuracy at scale.
