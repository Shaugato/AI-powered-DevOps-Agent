from __future__ import annotations

import json
from pathlib import Path

from app.main import app


if __name__ == "__main__":
    target = Path(__file__).resolve().parents[3] / "packages" / "shared" / "openapi.json"
    target.write_text(json.dumps(app.openapi(), indent=2), encoding="utf-8")
    print(f"Exported OpenAPI schema to {target}")

