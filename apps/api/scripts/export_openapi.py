"""Write the API's OpenAPI document to disk so the web app can generate types from it.

    python scripts/export_openapi.py ../web/openapi.json

The schema is a build artifact of the backend models: CI regenerates it and fails if the
committed copy is stale, so frontend and backend can't drift apart silently.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import Settings
from app.main import create_app


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "openapi.json")
    app = create_app(Settings(env="test", _env_file=None))  # type: ignore[call-arg]
    out.write_text(
        json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
