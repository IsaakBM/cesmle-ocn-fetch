#!/usr/bin/env python3
# ==============================================================================
#  Audit future climatology labels and prepare isolated time repairs
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Check the original and curated future trees by period and resolution
#    - Separate missing, duplicate, inaccessible and inconsistent products
#    - Repair a private copy only after checking an independent time reference
#
#  Usage
#    python3 operations/time_audit.py scan <new_report_directory>
#    python3 operations/time_audit.py repair --help
# ==============================================================================

"""Time coordinates and headers only. No production writes."""

import argparse
import csv
from collections import Counter
from pathlib import Path
import re
import shutil

import numpy as np
import netCDF4 as nc
from common import VARIABLES, b, member, p, private_out, require

# ==============================================================================
# Expected future product grammar
# ==============================================================================


def folders(root, variables):
    for var in variables:
        for scenario, window, _ in b.GROUPS[:9]:
            for grid in b.GRIDS:
                future = root / "ocean_downscaling_products/future"
                for model in b.MODELS:
                    rel = Path(model) / member(model) / scenario / var
                    if var != "current_speed":
                        yield root / "downscaled" / rel / grid / window, window, var
                    yield future / rel / window / grid, window, var
                for stat in b.STATS:
                    yield future / "ensemble" / stat / scenario / var / window / grid, window, var


def label(path):
    tags = re.findall(r"_(month|season)_([^_.]+)(?=_|\.)", path.name)
    if not tags:
        return ""
    require(len(tags) == 1, "Multiple period labels")
    kind, value = tags[0]
    require(value in b.PERIODS and p.tag(value) == kind + "_" + value + "_", "Invalid period label")
    return value


def check_time(ds, window, token):
    p.verify_time(ds, window, token, True)
    require(
        ds["time"].dimensions == ("time",) and ds["time_bnds"].dimensions[0] == "time",
        "Misaligned time dimensions",
    )
    if not token:
        require(
            not {"climatology_month", "climatology_season"}.intersection(ds.ncattrs())
            and getattr(ds, "climatology_product_type", "") not in ("monthly", "seasonal"),
            "Period in whole window",
        )


def scan_folder(directory, window, tokens):
    try:
        files = [f for f in directory.iterdir() if f.suffix == ".nc"]
    except OSError as exc:
        for t in tokens:
            yield (
                t,
                directory,
                "ABSENT_PATH" if isinstance(exc, FileNotFoundError) else "UNKNOWN",
                str(exc),
            )
        return
    groups = {t: [] for t in tokens}
    for f in files:
        try:
            token = label(f)
            require(token in groups and window in f.name, "Wrong window or period")
            groups[token].append(f)
        except ValueError as e:
            yield "?", f, "NAME", str(e)
    for t, paths in groups.items():
        if len(paths) != 1:
            yield t, directory, "DUPLICATE" if paths else "NO_FILE", " ".join(f.name for f in paths)
            continue
        path = paths[0]
        try:
            with nc.Dataset(path) as ds:
                check_time(ds, window, t)
            yield t, path, "PASS", ""
        except (OSError, RuntimeError) as e:
            yield t, path, "UNKNOWN", str(e)
        except (ValueError, IndexError, KeyError, AttributeError, TypeError, AssertionError) as e:
            yield t, path, "REVIEW", str(e)[:350]


def scan(root, out, variables):
    """Treat a missing parent tree as unavailable storage, never as missing science."""
    for sub in ("ocean_downscaling_products/future", "downscaled"):
        require(
            (root / sub).is_dir() and next((root / sub).iterdir(), None) is not None,
            "Storage unavailable: " + sub,
        )
    totals = Counter()
    with (out / "headers.csv").open("x", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["variable", "window", "period", "path", "status", "detail"])
        for directory, win, var in folders(root, variables):
            for d, tokens in (("", [""]), ("monthly", b.PERIODS[5:]), ("seasonal", b.PERIODS[1:5])):
                for t, path, state, msg in scan_folder(directory / d, win, tokens):
                    writer.writerow([var, win, t or "whole", path, state, msg])
                    totals[var, state] += 1
    with (out / "summary.csv").open("x", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["variable", "status", "files"])
        for (var, state), n in sorted(totals.items()):
            print(var, state, n)
            writer.writerow([var, state, n])
    return all(s == "PASS" for v, s in totals)


# ==============================================================================
# Metadata-only candidate copies
# ==============================================================================


def repair(source, reference, out, window):
    """Require independent period evidence. Never infer which data were averaged from dates alone."""
    token = label(source)
    require(
        token
        and token == label(reference)
        and window in source.name
        and window in reference.name
        and not source.samefile(reference),
        "Need a distinct canonical file for the same named period",
    )
    original = p.sha(source)
    refhash = p.sha(reference)
    candidate = out / ("candidate-" + source.name)
    with nc.Dataset(reference) as ref, nc.Dataset(source) as src:
        check_time(ref, window, token)
        keys = ["climatology_product_type", "climatology_selected_timesteps"]
        keys += (
            ["climatology_month"]
            if token.isdigit()
            else ["climatology_season", "climatology_season_years", "climatology_weighting"]
        )
        require(
            all(str(src.getncattr(k)) == str(ref.getncattr(k)) for k in keys),
            "Period or sample selection differs",
        )
        require(
            not hasattr(src, "climatology_season" if token.isdigit() else "climatology_month"),
            "Conflicting labels",
        )
        require(
            src["time"].shape == (1,)
            and src["time_bnds"].shape == (1, 2)
            and all(
                getattr(src["time"], a, "time_bnds") == "time_bnds"
                for a in ("bounds", "climatology")
            ),
            "Review detached bounds manually",
        )
        require(
            src["time"].dimensions == ("time",) and src["time_bnds"].dimensions[0] == "time",
            "Wrong dimensions",
        )
        shutil.copyfile(source, candidate)
        with nc.Dataset(candidate, "r+") as ds:
            for name in ("time", "time_bnds"):
                var = ds[name]
                require(
                    var.dtype.kind in "if"
                    and not {"scale_factor", "add_offset"}.intersection(var.ncattrs()),
                    "Packed time",
                )
                var.units = ref[name].units
                var.calendar = ref[name].calendar
                var[:] = ref[name][:]
            if hasattr(ds["time"], "bounds"):
                ds["time"].delncattr("bounds")
            ds["time"].climatology = "time_bnds"
            for attr in ("climatology_window_start", "climatology_window_end"):
                ds.setncattr(attr, ref.getncattr(attr))
        with nc.Dataset(candidate) as ds:
            check_time(ds, window, token)
            require(
                set(src.variables) == set(ds.variables) and not src.groups,
                "Review nested variables manually",
            )
            for name, v in src.variables.items():
                if name in ("time", "time_bnds"):
                    continue
                w = ds[name]
                v.set_auto_maskandscale(False)
                w.set_auto_maskandscale(False)
                for idx in np.ndindex(v.shape[:-2]) if v.ndim > 2 else [()]:
                    np.testing.assert_array_equal(v[idx or ...], w[idx or ...])
    require(p.sha(source) == original and p.sha(reference) == refhash, "Inputs changed")
    result = out / source.name
    candidate.rename(result)
    print("[PASS ] Verified private copy", result, p.sha(result))


# ==============================================================================
# Entry point
# ==============================================================================

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    a = sub.add_parser("scan")
    a.add_argument("out", type=Path)
    a.add_argument("--variables", nargs="+", choices=VARIABLES, default=VARIABLES)
    a = sub.add_parser("repair")
    for name in ("source", "reference", "out"):
        a.add_argument(name, type=Path)
    a.add_argument("window", choices=b.WINDOWS)
    args = parser.parse_args()
    dest = private_out(args.out)
    if args.action == "scan":
        if not scan(p.SB5, dest, args.variables):
            raise SystemExit(2)
    else:
        repair(args.source, args.reference, dest, args.window)
