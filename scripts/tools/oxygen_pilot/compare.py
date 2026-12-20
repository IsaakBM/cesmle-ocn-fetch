"""Local sensitivity test of the o2 addition step. No production file dependencies."""
from collections import defaultdict
import csv
from itertools import product
import math
from pathlib import Path
from statistics import mean, stdev
import sys

MODELS = ("CNRM-ESM2-1", "IPSL-CM6A-LR", "MPI-ESM1-2-HR", "MPI-ESM1-2-LR", "UKESM1-0-LL")
SLICES = ("annual", "month_01", "season_DJF", "season_MAM", "season_JJA", "season_SON")
COORD = ("slice", "depth_m", "lat", "lon")


def factor(unit):
    """Exact whitelist, expressed relative to mmol/m³. Case matters."""
    if unit in ("mol m-3", "mol m^-3", "mol/m3", "mol/m³"):
        return 1000
    if unit in ("mmol m-3", "mmol m^-3", "mmol/m3", "mmol/m³"):
        return 1
    raise ValueError(f"Unsupported or missing oxygen unit {unit!r}")


def candidates(b, h, f, d):
    """Arguments in mmol/m³. Require paired unfilled inputs for all methods."""
    if not all(map(math.isfinite, (b, h, f, d))):
        return {"status": "missing"}
    if min(b, h, f) < 0:
        return {"status": "negative_input"}
    if abs(f - h - d) > 2e-6:
        raise ValueError(f"Delta mismatch in mmol/m³: {f} - {h} vs {d}")
    raw = b + d
    limit = d < 0 and 0 <= b < h
    limited = b * (f / h) if limit else raw
    if limited < 0:
        raise ValueError("Negative result after decline limit. Check source precision.")
    return dict(status="ok", raw=raw, floored=max(0., raw), limited=limited,
                negative_only=limited if raw < 0 else raw,
                below_zero=int(raw < 0), used_fraction=int(limit),
                changed_nonnegative=int(limit and raw >= 0))


def member(row):
    data = {k: row[k] for k in (*COORD, "model")}
    for name in ("baseline", "historical", "future", "delta"):
        data[name] = float(row[name]) * factor(row[name + "_unit"])
    data["delta_factor"] = factor(row["delta_unit"])
    data.update(candidates(data["baseline"], data["historical"], data["future"], data["delta"]))
    return data


def ensemble(key, rows):
    valid = [r for r in rows if r["status"] == "ok"]
    result = dict(zip(COORD, key))
    result["n"] = len(valid)
    for field in ("below_zero", "used_fraction", "changed_nonnegative"):
        result[field] = sum(r[field] for r in valid)
    for method in ("raw", "floored", "limited", "negative_only"):
        values = [r[method] for r in valid]
        result[method + "_mean"] = mean(values) if values else None
        result[method + "_sd"] = stdev(values) if len(values) > 1 else None
    return result


def compare(rows):
    groups = defaultdict(dict)
    for row in rows:
        key = (row["slice"], float(row["depth_m"]), int(row["lat"]), int(row["lon"]))
        if row["model"] in groups[key]:
            raise ValueError(f"Duplicate model at {key}")
        groups[key][row["model"]] = member(row)
    expected = set(product(SLICES, [318.127, 380.213, 453.938, 541.089],
                           [-55, -45, -35, -25, -15, -10, -5, -1], range(-94, -78)))
    if set(groups) != expected:
        raise ValueError("Unexpected or incomplete sample grid")
    members, ensembles = [], []
    for key, group in groups.items():
        if set(group) != set(MODELS):
            raise ValueError(f"Unexpected model membership at {key}")
        if len({str(r["baseline"]) for r in group.values()}) != 1:
            raise ValueError(f"Different hindcasts at {key}")
        members.extend(group.values())
        ensembles.append(ensemble(key, group.values()))
    return members, ensembles


def summarize(label, rows, cells):
    valid = [r for r in rows if r["status"] == "ok"]
    affected = [r for r in cells if r["n"] == 5 and r["below_zero"]]
    stats = dict(sample=label, paired=len(valid), excluded=len(rows)-len(valid),
                 negative=sum(r["below_zero"] for r in valid),
                 minimum=min((r["raw"] for r in valid), default=None),
                 changed_nonnegative=sum(r["changed_nonnegative"] for r in valid),
                 complete=sum(r["n"] == 5 for r in cells), affected=len(affected))
    for method in ("floored", "limited", "negative_only"):
        for metric in ("mean", "sd"):
            field = method + "_" + metric
            stats[field] = mean(r[field] for r in affected) if affected else None
    return stats


def write(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)


def main(path):
    with path.open() as stream:
        members, ensembles = compare(csv.DictReader(stream))
    by_slice = [summarize(s, [r for r in members if r["slice"] == s],
                          [r for r in ensembles if r["slice"] == s]) for s in SLICES]
    by_model = []
    for s, m in product(SLICES, MODELS):
        rows = [r for r in members if r["slice"] == s and r["model"] == m]
        result = summarize(s, rows, [])
        by_model.append(dict(model=m, **{k: result[k] for k in (
            "sample", "paired", "excluded", "negative", "minimum", "changed_nonnegative")}))
    for name, rows in (("members", members), ("ensembles", ensembles),
                       ("by_slice", by_slice), ("by_model", by_model)):
        write(path.with_name(name + ".csv"), rows)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
