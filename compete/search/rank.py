"""Ranking: who gets into the top N, then in what order.

1. Line guarantee: every product line of the target gets its best-scoring rival (or the
   best `per_line` rivals) into the list, so a multi-product company sees its e-signature,
   commerce and CMS competitors, not 25 photo editors.
2. The remaining slots go by score with a soft diversity penalty (x decay per earlier pick
   on the same line), so a much stronger candidate still wins.
3. Final order is by score; unverified leads go last. One entry per corporate group.
"""

from collections import Counter


def rank(rows, lines, limit, decay=0.9, fill_unverified=True, per_line=1, line_min_score=0.0):
    eligible = [r for r in rows if fill_unverified or r["status"] != "unverified"]
    best_per_group = {}
    for row in eligible:
        group = row.get("group_id") or row["id"]
        current = best_per_group.get(group)
        if current is None or (row["status"] == "unverified", -row["score"]) < (current["status"] == "unverified", -current["score"]):
            best_per_group[group] = row
    remaining = sorted(best_per_group.values(), key=lambda r: (r["status"] == "unverified", -r["score"], r["name"].lower()))
    chosen, picked = [], set()
    used = Counter()      # picks per main line (diversity penalty)
    served = Counter()    # picks covering a line at all (line guarantee)

    def covered(row):
        return {item["line"] for item in (row.get("content") or {}).get("lines", [])}

    def main_line(row):
        lines = (row.get("content") or {}).get("lines") or []
        return lines[0]["line"] if lines else row.get("matched_offering")

    def take(row):
        chosen.append(row)
        picked.add(row["id"])
        used[main_line(row)] += 1
        for line in covered(row):
            served[line] += 1

    labels = [line["label"] if isinstance(line, dict) else line for line in lines]
    if len(labels) > 1 and per_line > 0:
        for label in labels:
            if len(chosen) >= limit:
                break
            for row in remaining:
                if served[label] >= per_line:
                    break
                # A guaranteed slot needs a real substitute: not a lead, not an adjacent
                # business role (e.g. an agency implementing the product).
                if row["id"] in picked or row["status"] == "unverified" or row["score"] < line_min_score or row.get("role") == "partial":
                    continue
                if label in covered(row):
                    take(row)
    while len(chosen) < limit:
        candidates = [r for r in remaining if r["id"] not in picked]
        if not candidates:
            break

        def key(row):
            # Penalise by the candidate's main line (its strongest match), so a niche
            # rival cannot dodge the penalty through a weak secondary line.
            # Major players (high prominence) are penalised less for sharing a crowded line.
            weight = 1.0 - (row.get("features") or {}).get("prominence", 0.0)
            penalty = decay ** (used[main_line(row)] * weight) if len(labels) > 1 else 1.0
            return (row["status"] == "unverified", -row["score"] * penalty, row["name"].lower())

        take(min(candidates, key=key))
    chosen.sort(key=lambda r: (r["status"] == "unverified", -r["score"], r["name"].lower()))
    for position, row in enumerate(chosen, 1):
        row["rank"] = position
    return chosen
