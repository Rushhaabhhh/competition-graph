"""Paths for the local workbook, normalized directory and web app."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
WORKBOOK = DATA / "raw/500 Companies list(1).xlsx"
DIRECTORY = DATA / "companies.json"
COMPANY_DETAILS = DATA / "company_details.json"
DATABASE = DATA / "peerfinder.db"
INDEX = ROOT / "web/index.html"
