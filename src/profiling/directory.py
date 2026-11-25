"""Convert the source workbook into a minimal validated company directory."""

import argparse
import json
from pathlib import Path
from unicodedata import normalize

from src.storage.paths import DIRECTORY, WORKBOOK


def validate_directory(rows: list[dict]) -> list[dict]:
    """Normalize whitespace and Unicode and reject ambiguous identifiers."""
    if not isinstance(rows, list) or not rows:
        raise ValueError("The company directory must be a non-empty list")
    ids = set()
    names = set()
    cleaned = []
    for row in rows:
        company_id = row.get("id")
        raw_name = row.get("name")
        if type(company_id) is not int or company_id <= 0 or not isinstance(raw_name, str):
            raise ValueError("Each company needs a positive integer ID and a name")
        name = " ".join(normalize("NFC", raw_name).split())
        key = "".join(char for char in name.casefold() if char.isalnum())
        if not key or company_id in ids or key in names:
            raise ValueError(f"Blank or duplicate company at ID {company_id}")
        ids.add(company_id)
        names.add(key)
        cleaned.append({"id": company_id, "name": name})
    return cleaned


def read_workbook(path: Path) -> list[dict]:
    """Read the company ID and name columns from the source workbook."""
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = workbook.active.values
        header = tuple(next(rows, ()))
        if header[:2] != ("S.No.", "Company Name"):
            raise ValueError(f"Unexpected workbook headers in {path.name}")
        return validate_directory([
            {"id": row[0], "name": row[1]} for row in rows
            if row[0] is not None or row[1] is not None
        ])
    finally:
        workbook.close()


def read_json(path: Path) -> list[dict]:
    """Load and validate the normalized company JSON."""
    return validate_directory(json.loads(path.read_text(encoding="utf-8")))


def main() -> None:
    """Write the directory JSON using the workbook as its source."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workbook", type=Path, default=WORKBOOK)
    parser.add_argument("--output", type=Path, default=DIRECTORY)
    args = parser.parse_args()
    rows = read_workbook(args.workbook)
    args.output.write_text(
        json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    print(f"Exported {len(rows)} companies to {args.output}")


if __name__ == "__main__":
    main()
