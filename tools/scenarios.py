"""Write deterministic, fictional hiring scenarios and replay windows."""
from argparse import ArgumentParser
from datetime import date, timedelta
import json
from pathlib import Path
import random

CUTOFF = date(2026, 11, 20)
SCENARIOS = {
    "S1": "Repeated own hiring sources and a planted ranking preference",
    "S2": "Thin exact seniority scope with better-supported broader evidence",
    "S3": "Company with no hiring history",
    "S4": "A weekly hiring burst whose weights are reduced",
    "S5": "Dominant market supplier",
    "S6": "Title aliases including SRE, platform engineer and Ingeniero DevOps",
    "S7": "Internal transfers",
    "S8": "Unresolved employers and an imprecise start date",
    "S9": "Remote hires and distinct work markets",
    "S10": "A hire first observed after the cutoff",
}


def write(path, values):
    with path.open("w", encoding="utf-8") as stream:
        for value in values:
            stream.write(json.dumps(value, ensure_ascii=False) + "\n")


def generate(folder, shuffle=False):
    folder.mkdir(parents=True, exist_ok=True)
    companies, profiles, windows = [], [], []
    identities = [key.lower() for key in SCENARIOS] + ["source-a", "source-b", "source-c", "source-d", "supplier"]
    for identity in identities:
        text = ("Network resilience and kubernetes deployment engineering" if identity in {"s1", "s2", "s6"}
                else f"{identity} advisory operations industrial services")
        companies.append({"company_id": identity, "name": identity.upper() + " Fixture",
                          "id": identity, "about": text,
                          "industries": "Technology Information and Internet" if identity in {"s1", "s2", "s6"}
                          else "Business Consulting and Services",
                          "headquarters": "Mumbai", "country_code": "IN"})
    variants = ["DevOps Engineer", "Sr DevOps Engr", "Site Reliability Engineer", "SRE",
                "Platform Engineer", "Ingeniero DevOps"]
    def add(target, feeder, started, title="DevOps Engineer", band="senior", market="Mumbai", observed=CUTOFF):
        i = len(profiles) + 1
        start = str(started)
        previous_end = str(date.fromisoformat(start + "-01" if len(start) == 7 else start)-timedelta(days=1))
        profiles.append({"schema_version":"candidate-input-v1", "candidate_id":f"fixture-{i:04d}",
                         "source":"synthetic", "source_snapshot_id":str(observed), "observed_on":str(observed),
                         "profile_skills":["Kubernetes","Linux"],
                         "employment":[
                             {"job_id":f"{i}-1", "employer_ref":{"company_id":feeder}, "title":title,
                              "role_family":"devops","work_market":market,"start_date":"2022-01-01",
                              "end_date":previous_end},
                             {"job_id":f"{i}-2", "employer_ref":{"company_id":target}, "title":title,
                              "role_family":"devops", "work_market":market, "seniority_band":band,
                              "start_date":start,"end_date":None},
                         ]})
    for i in range(30):
        # Forty percent come from the three planted sources, split evenly.
        feeder = ["source-a", "source-b", "source-c"][i % 3] if i < 12 else ["supplier", "source-d"][i % 2]
        add("s1", feeder, CUTOFF-timedelta(days=50+i*5))
    add("s1","source-a", CUTOFF-timedelta(days=365))
    add("s1","source-a", CUTOFF-timedelta(days=366))
    for i in range(14):
        add("s2", ["source-a","supplier"][i%2], CUTOFF-timedelta(days=10+i*5), band="lead" if i<2 else "senior")
    for i in range(16):
        add("s4", "source-b", CUTOFF-timedelta(days=21), title=variants[i%6])
    for i in range(30):
        add("s5", "supplier" if i<24 else "source-d", CUTOFF-timedelta(days=8+i*5))
    for i in range(18):
        add("s6", "source-a", CUTOFF-timedelta(days=20+i*5), title=variants[i%6])
    for i in range(6):
        add("s7", "s7", CUTOFF-timedelta(days=20+i*10))
    for i in range(20):
        add("s8", "unknown-employer" if i<7 else "supplier", CUTOFF-timedelta(days=9+i*5))
    add("s8","supplier","2026-10")
    for i in range(12):
        add("s9", "source-b", CUTOFF-timedelta(days=11+i*5), market=["Remote (India)","Pune","Mumbai"][i%3])
    add("s10","source-a",CUTOFF-timedelta(days=20),observed=CUTOFF+timedelta(days=1))
    if shuffle:
        feeders = [row["employment"][0]["employer_ref"]["company_id"] for row in profiles
                   if row["employment"][-1]["employer_ref"]["company_id"] not in ("s7", "s10")]
        random.Random(71).shuffle(feeders)
        for row in profiles:
            if row["employment"][-1]["employer_ref"]["company_id"] not in ("s7", "s10"):
                row["employment"][0]["employer_ref"]["company_id"] = feeders.pop()
    for label in range(22):
        candidates = [{"candidate_id": f"c{i}", "base_score": 70-i*.025,"current_company_id":
                       "source-c" if i==16 else "supplier","title":"DevOps Engineer"} for i in range(22)]
        # Null windows balance every label across all positions independently of features.
        windows.append({"company_id":"s1","searched_on":"2026-11-20","role":"devops","market":"Mumbai","seniority":"senior",
                        "positive_ids":[f"c{label if shuffle else 16}"] ,"candidates":candidates})
    write(folder / "companies.jsonl", companies)
    write(folder / "candidates.jsonl", profiles)
    write(folder / "windows.jsonl", windows)
    (folder / "scenarios.json").write_text(json.dumps(SCENARIOS, indent=2) + "\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--null", action="store_true")
    args = parser.parse_args()
    generate(args.folder, args.null)
