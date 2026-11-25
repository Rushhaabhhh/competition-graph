"""Paths for the local workbook, normalized directory and web app."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
WORKBOOK = DATA / "raw/500 companies data.xlsx"
DIRECTORY = DATA / "companies.json"
COMPANY_DETAILS = DATA / "company_details.json"
DATABASE = DATA / "peerfinder.db"
INDEX = ROOT / "web/index.html"
