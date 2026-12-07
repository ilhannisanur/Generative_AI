"""Write the OpenAPI document to a file; the frontend generates its types from it.

Usage: uv run python -m app.export_openapi ../frontend/src/api/openapi.json
"""

import json
import sys
from pathlib import Path

from app.main import app


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: python -m app.export_openapi <output-path>")
    output = Path(sys.argv[1])
    document = json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"
    output.write_text(document, encoding="utf-8", newline="\n")
    print(f"Wrote {output}")


if __name__ == "__main__":
    main()
