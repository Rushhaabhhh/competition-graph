"""Project paths for reference inputs, private inputs, and generated files."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
REFERENCE = DATA / "reference"
EVALUATION = DATA / "evaluation"
LOCAL = DATA / "local"
DATABASE = DATA / "peerfinder.db"
WORKBOOK = LOCAL / "500 companies data.xlsx"
DIRECTORY = REFERENCE / "companies.json"
COMPANY_DETAILS = LOCAL / "company_details.json"
HIRING_SNAPSHOTS = LOCAL / "hiring_snapshots.json"
REVIEWED_PROFILES = REFERENCE / "reviewed_company_profiles.json"
VERIFIED_OFFERINGS = REFERENCE / "verified_offerings.json"
CAREER_BOARDS = REFERENCE / "career_boards.json"
SEMANTIC_SETTINGS = REFERENCE / "semantic_ranking.json"
INDEX = ROOT / "web/index.html"
