"""Load the checked-in inputs and optionally replay local data without API calls."""

import argparse
import json
from contextlib import closing

from src.hiring import snapshots
from src.profiling import catalog, company_details, verified_offerings
from src.storage import db
from src.storage.paths import REVIEWED_PROFILES


def load(con, *, include_local=True):
    """Load reference inputs and merge optional local evidence into SQLite."""
    counts = {"directory": db.load_directory(con)}
    if include_local:
        counts["company_details"] = company_details.load_details(con)
    counts["reviewed_profiles"] = catalog.import_reviewed(con, REVIEWED_PROFILES)
    counts["verified_offering_profiles"] = verified_offerings.load(con)
    if include_local:
        counts["hiring"] = snapshots.load(con)
    return counts


def main():
    """Run the offline import without resetting the database."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-only", action="store_true", help="Skip optional local inputs")
    args = parser.parse_args()
    with closing(db.connect()) as con:
        print(json.dumps(load(con, include_local=not args.reference_only), indent=2))


if __name__ == "__main__":
    main()
