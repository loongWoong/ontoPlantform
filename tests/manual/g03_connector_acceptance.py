"""G03: print the credential-free connector acceptance matrix."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from onto_platform.application.connector_acceptance import acceptance_report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", type=Path,
                        help="write the report to a JSON file")
    args = parser.parse_args()
    report = acceptance_report()
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.json:
        args.json.write_text(text, encoding="utf-8")
    print(text, end="")


if __name__ == "__main__":
    main()
