"""Compare frozen historical estimates with observed oxygen on a paired sample."""
from collections import defaultdict
import csv
from pathlib import Path
import sys

import numpy as np

from compare import MODELS, candidates, write

METHODS = ["unchanged", "floor", "limited", "negative_only"]
SOURCES = ["Argo1", "Argo2", "M90", "M91", "GP16"]


def climatology(date, freq):
    year, month = map(int, date.split("-")[:2])
    if freq == "annual":
        return "annual"
    if freq == "season":
        if (year, month) == (2014, 12):
            return None
        return ("DJF", "MAM", "JJA", "SON")[(month % 12)//3]
    return f"month_{month:02d}"


def bracket(grid, point):
    if point < grid[0] or point > grid[-1]:
        raise ValueError("Extrapolation")
    i = int(np.searchsorted(grid, point))
    if grid[i] == point:
        return [(i, 1.)]
    weight = (point-grid[i-1])/(grid[i]-grid[i-1])
    return [(i-1, 1-weight), (i, weight)]


def match(a, mask, axes, row):
    k, i, j = [int(row[c]) for c in ("k", "iy", "ix")]
    if row["source"] != "GP16":
        return a[:, k, i, j] if mask[k, i, j] else None
    # GP16 is near 12°S and misses the strict latitude cut. Interpolate the
    # inputs, never the corrected values. Require all four corners to be valid.
    summed = np.zeros(a.shape[0])
    for y, wy in bracket(axes[0], float(row["lat"])):
        for x, wx in bracket(axes[1], float(row["lon"])):
            if not mask[k, y, x]:
                return None
            summed += a[:, k, y, x]*wy*wx
    return summed


def comparisons(root):
    with (root/"profiles.csv").open() as f:
        profiles = list(csv.DictReader(f))
    with np.load(root.parent/"oxygen_history"/"validation.npz") as cache:
        axes = cache["lat"], cache["lon"]
        np.testing.assert_array_equal(cache["names"][1:], MODELS)
        for frequency in ("month", "season", "annual"):
            groups = defaultdict(list)
            for row in profiles:
                period = climatology(row["date"], frequency)
                if period:
                    groups[period].append(row)
            for period, rows in groups.items():
                key = "primary_"+period
                a, mask = cache[key], cache[key+"_valid"]
                for row in rows:
                    x = match(a, mask, axes, row)
                    if x is None:
                        continue
                    b, h, f = x[0], x[1:6], x[7:12]
                    preds = [candidates(b, m, l, l-m) for m, l in zip(h, f)]
                    if any(r["status"] != "ok" for r in preds):
                        raise ValueError("Invalid member on complete panel")
                    point = row["cast"] if row["source"] == "GP16" else f'{row["iy"]}_{row["ix"]}'
                    record = dict(**row, frequency=frequency, period=period,
                                  unit=f'{point}_{row["k"]}_{row["date"][:7]}',
                                  baseline=b, affected=sum(r["below_zero"] for r in preds))
                    for name, pred in zip(MODELS, preds):
                        for metric in ("raw", "floored", "limited", "negative_only"):
                            record[name+"_"+metric] = pred[metric]
                    yield record


def summary(rows, weighting="balanced"):
    groups = defaultdict(list)
    for i, row in enumerate(rows):
        key = row["unit"] if weighting == "balanced" else i
        groups[key].append(row)
    samples = list(groups.values())
    data = [g[0] for g in samples]
    obs = np.array([np.mean([float(r["observed"]) for r in g]) for g in samples])
    neg = np.array([[r[m+"_raw"] < 0 for m in MODELS] for r in data], dtype=bool).reshape(-1, 5)
    floor, limited = (np.array([[r[m+"_"+k] for m in MODELS] for r in data]).reshape(-1, 5)
                      for k in ("floored", "limited"))
    baseline = np.repeat(np.array([r["baseline"] for r in data])[:, None], 5, axis=1)
    for panel, mask in (("all", np.ones(len(obs), bool)), ("affected", neg.any(1)),
                        ("observed_lt1", obs < 1), ("observed_lt5", obs < 5),
                        ("negative_members", neg), ("changed_nonnegative", (~neg) & (floor != limited)),
                        ("baseline_lt20", baseline[:, 0] < 20)):
        if not mask.any():
            continue
        idx = mask.any(1) if mask.ndim == 2 else mask
        relevant = [r for g, keep in zip(samples, idx) if keep for r in g]
        target = np.broadcast_to(obs[:, None], neg.shape)[mask] if mask.ndim == 2 else obs[mask]
        line = dict(panel=panel, weighting=weighting, n=int(mask.sum()),
                    platforms=len({r["platform"] for r in relevant}),
                    profiles=len({r["cast"] for r in relevant}),
                    observed=target.mean())
        errors = {}
        negative_only = np.where(neg, limited, floor)
        for method, v in zip(METHODS, (baseline, floor, limited, negative_only)):
            pred = v[mask] if mask.ndim == 2 else v.mean(axis=1)[mask]
            errors[method] = abs(pred-target)
            line[method+"_mae"] = errors[method].mean()
            line[method+"_bias"] = (pred-target).mean()
            line[method+"_rmse"] = np.sqrt(((pred-target)**2).mean())
            if mask.ndim == 1 and method != "unchanged":
                line[method+"_sd"] = v[mask].std(axis=1, ddof=1).mean()
        line["limited_closer"] = int((errors["limited"] < errors["floor"]).sum())
        line["floor_closer"] = int((errors["limited"] > errors["floor"]).sum())
        for other in ("floor", "limited"):
            line["negative_only_beats_"+other] = int((errors["negative_only"] < errors[other]).sum())
            line["negative_only_loses_to_"+other] = int((errors["negative_only"] > errors[other]).sum())
        yield line


def main(root):
    matched = list(comparisons(root))
    write(root/"matched.csv", matched)
    with np.load(root.parent/"oxygen_history"/"validation.npz") as cache:
        lat, lon = cache["lat"], cache["lon"]
    results = []
    for freq in ("month", "season", "annual"):
        for source in SOURCES:
            rows = [r for r in matched if r["frequency"] == freq and r["source"] == source]
            if source != "GP16":
                strict = [r for r in rows if abs(float(r["z"])-float(r["level"])) <= 5
                          and abs(lat[int(r["iy"])]-float(r["lat"])) <= .25
                          and abs(lon[int(r["ix"])]-float(r["lon"])) <= .25]
                for score in summary(strict):
                    score["weighting"] = "tight"
                    results.append(dict(source=source, frequency=freq, **score))
            if source == "Argo1":
                precise = [r for r in rows if 0 <= float(r["error"]) <= 1]
                for score in summary(precise):
                    score["weighting"] = "error_le1"
                    results.append(dict(source=source, frequency=freq, **score))
                for wmo in sorted({r["platform"] for r in rows if r["affected"]}):
                    for score in summary([r for r in rows if r["platform"] == wmo]):
                        score["weighting"] = "float_"+wmo
                        results.append(dict(source=source, frequency=freq, **score))
            for weighting in ("balanced", "profiles"):
                for score in summary(rows, weighting):
                    results.append(dict(source=source, frequency=freq, **score))
    write(root/"scores.csv", results)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
