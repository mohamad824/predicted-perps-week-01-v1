#!/usr/bin/env python3
"""Volcano Perp Desk entrypoint.

Copies PREDICTED.json to /output/PREDICTED.json byte-identical and exits 0.
Source precedence: /bot/PREDICTED.json, then ./PREDICTED.json next to this file.
Falls back to a placeholder JSON object when neither source exists.
"""

import json
import os
import shutil
import stat
import sys

ENTRY_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = "/output"
OUTPUT_FILE = os.path.join(OUTPUT_DIR, "PREDICTED.json")
PLACEHOLDER = {"status": "placeholder", "message": "no PREDICTED.json source found"}


def main() -> int:
    sources = ["/bot/PREDICTED.json", os.path.join(ENTRY_DIR, "PREDICTED.json")]
    source = next((s for s in sources if os.path.isfile(s)), None)

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    if source is not None:
        shutil.copyfile(source, OUTPUT_FILE)
    else:
        with open(OUTPUT_FILE, "w", encoding="utf-8") as fh:
            json.dump(PLACEHOLDER, fh, sort_keys=True)
            fh.write("\n")

    os.chmod(OUTPUT_FILE, 0o644)
    return 0


if __name__ == "__main__":
    sys.exit(main())
