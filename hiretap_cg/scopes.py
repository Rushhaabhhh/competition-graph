"""Normalized request keys and the permitted widening order."""
from .histories import BANDS, canonical_market, canonical_role


def scope(role="", market="", seniority=""):
    if any(type(value) is not str or len(value) > 120 for value in (role, market, seniority)):
        raise ValueError("Invalid scope")
    band = {"all": "", "all_bands": ""}.get(seniority, seniority)
    if band and band not in BANDS:
        raise ValueError("Unknown seniority band")
    markets = sorted({canonical_market(part) for part in market.replace("|", ",").split(",")} - {""})
    return canonical_role(role), "|".join(markets), band


def backoff(value):
    role, market, band = value
    return tuple(dict.fromkeys(((role, market, band), (role, market, ""),
                                (role, "", band), (role, "", ""))))
