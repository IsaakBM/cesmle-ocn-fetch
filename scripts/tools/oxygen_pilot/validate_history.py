"""Compare three oxygen transfers against temporally held-out hindcast samples."""
from pathlib import Path
import sys

import numpy as np

from compare import MODELS, factor, write

SEASONS = {"DJF": (0, 1, 2), "MAM": (3, 4, 5), "JJA": (6, 7, 8), "SON": (9, 10, 11)}
SLICES = {"annual": tuple(range(1, 13)), **SEASONS,
          **{f"month_{i:02d}": (i,) for i in range(1, 13)}}
SPLITS = {"primary": (2006, 2011, 4), "early": (2006, 2009, 3), "late": (2009, 2012, 3)}
METHODS = ("unchanged", "floor", "limited", "negative_only")


def load(path):
    with np.load(path, allow_pickle=False) as archive:
        data = dict(archive)
    np.testing.assert_array_equal(data["names"], ["hindcast", *MODELS])
    np.testing.assert_array_equal(data["months"], [200512] +
                                  [100*y+m for y in range(2006, 2015) for m in range(1, 13)])
    if (data["days"].shape != (6, 109) or not np.all((data["days"] >= 28) & (data["days"] <= 31))
            or data["oxygen"].shape != (6, 109, 8, 15, 25)):
        raise ValueError("Incomplete monthly sample")
    for axis in ("lat", "lon", "depth"):
        if not np.all(np.diff(data[axis]) > 0):
            raise ValueError(f"Nonmonotonic {axis}")
    units = np.array([factor(unit) for unit in data["units"]], dtype=float)
    data["oxygen"] = data["oxygen"] * units[:, None, None, None, None]
    return data


def indices(start, size, token):
    # Index zero is December 2005. DJF belongs to the year containing January.
    return np.array([[12*(year-2006)+m for m in SLICES[token]]
                     for year in range(start, start+size)])


def climatology(data, start, size, token):
    idx = indices(start, size, token)
    block = data["oxygen"][:, idx]
    # Require complete months. Each season-year gets equal weight after the
    # source calendar's month-length weighting. Annual timmean weights months equally.
    if token in SEASONS:
        days = data["days"][:, idx]
        weights = days / days.sum(axis=2, keepdims=True)
        block = (block * weights[..., None, None, None]).sum(axis=2)
    else:
        block = block.mean(axis=2)
    return block.mean(axis=1)


def predict(b, h, f):
    """B is the early hindcast. Only model data enter the estimated change."""
    delta = f-h
    raw = b+delta
    limited = (delta < 0) & (b < h) & (h > 0)
    result = raw.copy()
    np.divide(b*f, h, out=result, where=limited)
    return raw, np.maximum(raw, 0), result, limited


def score(values, target):
    error = values-target
    return dict(mae=np.abs(error).mean(), bias=error.mean(), rmse=np.sqrt((error**2).mean()),
                mean=values.mean(), target_mean=target.mean())


def edges(x, target, valid, axis, coords):
    # Adjacent levels per 100 m, or adjacent 1-degree longitude intervals.
    good = np.take(valid, range(valid.shape[axis]-1), axis) & np.take(
        valid, range(1, valid.shape[axis]), axis)
    shape = [1]*valid.ndim
    shape[axis] = -1
    scale = (100 if axis == 0 else 1) / np.diff(coords.astype(float)).reshape(shape)
    error = np.diff(x-target, axis=axis)*scale
    return np.abs(error[good]).mean() if good.any() else None


def evaluate(data, split, token, results, members, diagnostics, arrays):
    start, end, size = SPLITS[split]
    early = climatology(data, start, size, token)
    late = climatology(data, end, size, token)
    b, h = early[0], early[1:]
    target, f = late[0], late[1:]
    raw, floor, limited, fraction = predict(b, h, f)
    valid = np.all(np.isfinite(early) & np.isfinite(late) & (early >= 0) & (late >= 0), axis=0)
    if not valid.any() or np.any(limited[:, valid] < 0):
        raise ValueError(f"Invalid panel for {split} {token}")
    negative = raw < 0
    # A negative sum implies a decline and B < H for valid nonnegative inputs.
    negative_only = np.where(negative, limited, raw)
    header = dict(split=split, period=token)
    key = f"{split}_{token}"
    arrays[key] = np.concatenate([early, late, raw, floor, limited])
    arrays[key+"_valid"] = valid
    arrays[key+"_negative_only"] = negative_only
    panels = {"all": valid, "any_negative": valid & negative.any(axis=0),
              "changed_positive_only": valid & fraction.any(axis=0) & ~negative.any(axis=0),
              "baseline_lt20": valid & (b < 20), "baseline_20_50": valid & (b >= 20) & (b < 50),
              "baseline_ge50": valid & (b >= 50)}
    if split == "primary":
        for k, depth in enumerate(data["depth"]):
            panels[f"{depth:.3f}m"] = valid & (np.arange(len(data["depth"]))[:, None, None] == k)
        for k, lat in enumerate(data["lat"]):
            panels[f"lat_{lat}"] = valid & (np.arange(len(data["lat"]))[None, :, None] == k)
    for method, values in zip(METHODS, [None, floor, limited, negative_only]):
        est = b if values is None else values.mean(axis=0)
        sd = None if values is None else values.std(axis=0, ddof=1)
        for panel, mask in panels.items():
            if mask.any():
                results.append(dict(**header, panel=panel, method=method, n=int(mask.sum()),
                                    **score(est[mask], target[mask]),
                                    mean_sd=None if sd is None else sd[mask].mean()))
        row = dict(**header, method=method, n=int(valid.sum()),
                   vertical_mae_100m=edges(est, target, valid, 0, data["depth"]),
                   zonal_mae_degree=edges(est, target, valid, 2, data["lon"]))
        for threshold in (5, 20, 50):
            observed, predicted = target[valid] < threshold, est[valid] < threshold
            if observed.any():
                row[f"target_mean_lt{threshold}"] = target[valid][observed].mean()
                row[f"estimated_mean_on_target_lt{threshold}"] = est[valid][observed].mean()
            row.update({f"target_lt{threshold}": int(observed.sum()),
                        f"estimated_lt{threshold}": int(predicted.sum()),
                        f"misses_lt{threshold}": int((observed & ~predicted).sum()),
                        f"false_positives_lt{threshold}": int((~observed & predicted).sum())})
        diagnostics.append(row)
    for i, model in enumerate(MODELS):
        for label, mask in [("all", valid), ("raw_negative", valid & negative[i]),
                            ("changed_nonnegative", valid & fraction[i] & ~negative[i])]:
            if not mask.any():
                continue
            row = dict(**header, model=model, panel=label, n=int(mask.sum()),
                       n_target_zero=int((target[mask] == 0).sum()))
            for method, values in zip(METHODS, (b, floor[i], limited[i], negative_only[i])):
                row[method+"_ae_sum"] = np.abs((values-target)[mask]).sum()
                row[method+"_zeros"] = int((values[mask] == 0).sum())
            members.append(row)


def main(folder):
    data = load(folder / "months.npz")
    results, members, diagnostics = [], [], []
    arrays = {k: data[k] for k in ("lat", "lon", "depth", "names")}
    for split in SPLITS:
        for token in SLICES:
            evaluate(data, split, token, results, members, diagnostics, arrays)
    write(folder / "ensemble.csv", results)
    write(folder / "members.csv", members)
    write(folder / "diagnostics.csv", diagnostics)
    np.savez_compressed(folder / "validation.npz", **arrays)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
