"""Recompute the README retrieval tables from anonymous group counts, offline."""
import csv
import random
from pathlib import Path


def read_results():
    result = {}
    with Path(__file__).with_name("retrieval.csv").open(encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            group = int(row.pop("group"))
            mode = row.pop("mode")
            base = row.pop("baseline")
            assert base == ("deep" if mode in ("deep", "deep6") else "two")
            counts = {k: int(v) for k, v in row.items()}
            assert group not in result.setdefault(mode, {})
            assert 0 <= counts["full"] <= counts["hit"] <= counts["n"]
            assert 0 <= counts["correct"] <= counts["n"]
            result[mode][group] = counts
    for mode, rows in result.items():
        assert set(rows) == set(range(1, 45))
        assert sum(r["n"] for r in rows.values()) == 180
        baseline = result["deep" if mode in ("deep", "deep6") else "two"]
        for group, r in rows.items():
            base = baseline[group]["correct"]
            assert r["n"] == baseline[group]["n"] == result["two"][group]["n"]
            assert 0 <= r["wins"] <= r["n"] - base and 0 <= r["losses"] <= base
            assert r["correct"] - base == r["wins"] - r["losses"]
    return result


def compare(new, old):
    """Paired bootstrap with whole conversations as the resampling unit."""
    rng = random.Random(37)
    groups = sorted(new)
    changes = []
    for _ in range(5000):
        sample = rng.choices(groups, k=len(groups))
        delta = sum(new[i]["correct"] - old[i]["correct"] for i in sample)
        changes.append(100 * delta / sum(new[i]["n"] for i in sample))
    changes.sort()
    return round(changes[125], 1), round(changes[4874], 1)


if __name__ == "__main__":
    results = read_results()
    print("method  correct  accuracy  hit  full  baseline  wins  losses")
    for mode, rows in results.items():
        totals = {key: sum(r[key] for r in rows.values()) for key in rows[1]}
        baseline = "deep" if mode in ("deep", "deep6") else "two"
        print(mode, totals["correct"], f'{totals["correct"]/totals["n"]:.1%}',
              totals["hit"], totals["full"], baseline, totals["wins"], totals["losses"])
    for new, old in [("six", "two"), ("six", "vector"), ("six", "basic10"), ("deep6", "deep")]:
        print(new, "vs", old, "95% CI (percentage points)", compare(results[new], results[old]))
