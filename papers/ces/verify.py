"""Recompute Table 1, paired intervals and the conditional random control."""
import csv
import random
from math import comb
from pathlib import Path

with Path(__file__).with_name("groups.csv").open() as stream:
    groups = {}
    for row in csv.DictReader(stream):
        arm = row.pop("arm")
        index = int(row.pop("group"))
        assert index not in groups.setdefault(arm, {})
        groups[arm][index] = {key: int(value) for key, value in row.items()}


def total(arm, metric):
    return sum(row[metric] for row in groups[arm].values())


def interval(arm):
    rng = random.Random(37)
    diffs = []
    for _ in range(5000):
        ids = rng.choices(range(1, 45), k=44)
        delta = sum(groups[arm][i]["correct"] - groups["control"][i]["correct"] for i in ids)
        diffs.append(100 * delta / sum(groups[arm][i]["n"] for i in ids))
    diffs.sort()
    return round(diffs[125], 1), round(diffs[4874], 1)


if __name__ == "__main__":
    metrics = "correct d1 d2 d3 gains losses any full changes".split()
    print("arm", *metrics, "mean_tokens CI_pp")
    for arm, table in groups.items():
        assert set(table) == set(range(1, 45)) and total(arm, "n") == 180
        for i, r in table.items():
            assert r["n"] == groups["control"][i]["n"]
            assert r["correct"] == r["d1"] + r["d2"] + r["d3"]
            assert r["correct"] - groups["control"][i]["correct"] == r["gains"] - r["losses"]
            assert 0 <= r["full"] <= r["any"] <= r["n"]
        print(arm, *(total(arm, m) for m in metrics), round(total(arm, "tokens") / 180), interval(arm))

    a, b, c = [total("both", "single_" + key) for key in ("win", "loss", "tie")]
    size = total("guard", "changes")
    delta = total("guard", "correct") - total("control", "correct")
    ways = sum(comb(a, g) * comb(b, l) * comb(c, size - g - l)
               for g in range(a + 1) for l in range(b + 1)
               if g - l >= delta and 0 <= size - g - l <= c)
    print("pool", a, b, c, "draws", size, "tail probability", ways / comb(a + b + c, size))
    print("relative reduction", 1 - size / total("both", "changes"))
