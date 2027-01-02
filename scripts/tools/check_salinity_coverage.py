#!/usr/bin/env python3
# ==============================================================================
#  Check the native whole-period salinity grid against its baseline and reference
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Offline comparison only.
#
#  python3 -IB scripts/tools/check_salinity_coverage.py --help
#  Read four private NetCDFs and a worker log or two sealed receipt sets.
#  Emit JSON to stdout only.
#  See docs/salinity_benchmark.md for the pinned case and interpretation.
# ==============================================================================

"""Compare a full native salinity candidate without adopting or modifying it."""

import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

import netCDF4 as nc
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import benchmark_salinity as bench
from benchmark_salinity import require


# ==============================================================================
#  1. Bind the empty plane to the reviewed parents and historical addition
# ==============================================================================

REFERENCE = "971a2b704fb4166c76a8d339605847060f5593c7be3488acb07c5bde06c16cbd"
EMPTY_INDEX = 49
EMPTY_DEPTH = 5727.9169921875
HISTORICAL = {
    "ANOMALY CELLS FILLED": 39687597,
    "ANOMALY FORCE FILLED": 31119380,
    "ANOMALY FALLBACK ZERO": 1305644,
    "TOP ANOMALY FILLED": 16278192,
    "OUTPUT BELOW CLIPPED": 1693,
    "OUTPUT ABOVE CLIPPED": 0,
}
SPATIAL = {"depth": {"units": "m", "positive": "down"},
           "lat": {"units": "degrees_north"}, "lon": {"units": "degrees_east"}}


def identities(paths, pins):
    """Reject aliases and changed bytes even on a filesystem with coarse clocks."""
    def identity(path):
        stat = path.stat()
        return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns

    seen = {}
    for role, path in paths.items():
        require(path.is_file() and path.resolve(strict=True) == path, f"Unsafe {role} path")
        before = identity(path)
        require(all(before[:2] != old[:2] for old in seen.values()), f"Repeated file for {role}")
        require(bench.digest(path) == pins[role] and identity(path) == before, f"Changed {role}")
        seen[role] = before
    return seen


def finite(variable):
    array = np.ma.asarray(variable[:])
    require(not np.ma.getmaskarray(array).any() and np.isfinite(array.data).all(),
            f"Invalid coordinate {variable.name}")
    return array.data


def check_grid(datasets):
    for ds in datasets:
        so = ds["so"]
        require(so.dimensions == bench.AXES and so.shape == bench.SHAPE
                and so.dtype.kind == "f" and so.dtype.itemsize <= 8, "Unexpected salinity grid")
        for name in bench.AXES[1:]:
            axis = ds[name]
            require(axis.dimensions == (name,) and np.array_equal(finite(axis), finite(datasets[0][name])),
                    f"Changed coordinate {name}")
    require(float(datasets[0]["depth"][EMPTY_INDEX]) == EMPTY_DEPTH, "Wrong deepest level")


def dates(ds):
    """Decode the stored epoch without replacing absent bounds attributes."""
    time = ds["time"]
    bounds = ds[time.climatology]
    require(time.dimensions == ("time",) and bounds.dimensions == ("time", "bnds")
            and bounds.shape == (1, 2) and not hasattr(time, "bounds"), "Ambiguous time axes")

    def decode(field):
        calendar = getattr(field, "calendar", time.calendar)
        units = getattr(field, "units", time.units)
        values = finite(field).ravel()
        require(calendar == "proleptic_gregorian" and units.startswith("days since ")
                and np.equal(values, np.floor(values)).all(), "Unexpected time encoding")
        return [d.isoformat() for d in nc.num2date(values, units, calendar)]

    return dict(declared=[ds.climatology_window_start, ds.climatology_window_end],
                timestamp=decode(time), limits=decode(bounds), inherited_epoch=not hasattr(bounds, "units"))


def metadata(base, delta, reference, candidate):
    expected = dict(declared=["2050-01-01", "2060-12-31"], timestamp=["2055-07-02T00:00:00"],
                    limits=["2050-01-01T00:00:00", "2060-12-31T00:00:00"], inherited_epoch=False)
    anomaly = dates(delta)
    require(anomaly == dict(expected, limits=["2055-07-02T00:00:00", "2066-07-01T00:00:00"],
                            inherited_epoch=True), "Unexpected anomaly clock")
    require(dates(reference) == expected and not hasattr(reference["so"], "units")
            and reference.history == base.history, "Unexpected historical reference")
    require(base["so"].units == "1e-3" and delta["so"].units == "0.001"
            and delta.source_id == "IPSL-CM6A-LR" and delta.experiment_id == "ssp245"
            and delta.variant_label == "r1i1p1f1" and int(delta.climatology_selected_timesteps) == 132,
            "Unexpected parents")
    issues = []
    for name, attrs in SPATIAL.items():
        for key, value in attrs.items():
            require(all(getattr(ds[name], key, None) == value for ds in (base, delta)),
                    f"Unexpected parent {name}.{key}")
            if getattr(candidate[name], key, None) != value:
                issues.append(f"{name}.{key}")
    field = candidate["so"]
    if getattr(field, "units", None) not in ("1e-3", "0.001"):
        issues.append("so.units")
    for key, value in (("anomaly_mode", "additive"), ("anomaly_apply_formula", "baseline + anomaly"),
                       ("output_bounds_applied", "lower=0.0, upper=None")):
        if getattr(field, key, None) != value:
            issues.append(key)
    clock = dates(candidate)
    if clock != expected:
        issues.append("candidate time")
    return dict(candidate_issues=issues, candidate=clock, anomaly=anomaly, anomaly_bounds_conflict=True,
                reference_units=None, reference_lineage="unverified")


# ==============================================================================
#  2. Compare every cell, including shared dry cells and valid zeros
# ==============================================================================

def strip(field, key, shape):
    array = np.ma.asarray(field[key])
    require(array.shape == shape and array.dtype.kind == "f" and array.dtype.itemsize <= 8,
            "Invalid decoded salinity strip")
    values = array.data.astype(np.float64, copy=False)
    mask = np.ma.getmaskarray(array)
    if np.isnan(getattr(field, "_FillValue", 0.0)):
        mask = mask | np.isnan(values)
    require(not np.isinf(values).any() and np.isfinite(values[~mask]).all(), "Invalid salinity values")
    return values, mask


def coverage_status(index, supported, masks_match):
    """Matching counts cannot substitute for evidence about mask positions."""
    if (supported == 0) != (index == EMPTY_INDEX) or masks_match is False:
        return "failed"
    if masks_match is None:
        return "unverified"
    return "no baseline support" if not supported else "supported"


def compare_planes(base, reference, candidate):
    """Called after authenticating the complete parent grid. Never infer support from a crop."""
    _, levels, height, width = bench.SHAPE
    rows = []
    for z in range(levels):
        row = dict(index=z, supported=0, valid=0, missing=0, mask_changes=0, reference_mask_changes=0,
                   candidate_mask_changes=0, differences=0, negative_cells=0, zeros=0, max_abs=0.0)
        for start in range(0, height, 64):
            stop = min(start + 64, height)
            key = (0, z, slice(start, stop), slice(None))
            shape = (stop - start, width)
            _, dry = strip(base["so"], key, shape)
            a, ma = strip(reference["so"], key, shape)
            b, mb = strip(candidate["so"], key, shape)
            valid = ~(ma | mb)
            row["supported"] += int((~dry).sum())
            row["reference_mask_changes"] += int((ma != dry).sum())
            row["candidate_mask_changes"] += int((mb != dry).sum())
            row["mask_changes"] += int((ma != mb).sum())
            row["valid"] += int(valid.sum())
            row["missing"] += int((ma & mb).sum())
            row["negative_cells"] += int((((a < 0) & ~ma) | ((b < 0) & ~mb)).sum())
            row["zeros"] += int(((b == 0) & ~mb).sum())
            row["differences"] += int(((a != b) & valid).sum())
            row["max_abs"] = max(row["max_abs"], float(np.abs(a[valid] - b[valid]).max(initial=0)))
        require(row["valid"] + row["missing"] + row["mask_changes"] == height * width,
                "Incomplete plane")
        matching_masks = not (row["reference_mask_changes"] or row["candidate_mask_changes"])
        row["coverage"] = coverage_status(z, row["supported"], matching_masks)
        if not row["valid"]:
            row["max_abs"] = None
        rows.append(row)

    totals = {key: sum(row[key] for row in rows) for key in rows[0]
              if key not in ("index", "max_abs", "coverage")}
    coverage = all(row["coverage"] in ("supported", "no baseline support") for row in rows)
    exact = coverage and not (totals["differences"] or totals["negative_cells"])
    return dict(coverage_passed=coverage, exact_on_support=exact, by_depth=rows, totals=totals,
                max_abs=max((r["max_abs"] for r in rows if r["valid"]), default=None), atol=0, rtol=0)


# ==============================================================================
#  3. Read-only local comparison. No release or scientific approval path
# ==============================================================================

def qc_passed(counts):
    return (all(counts[key] == n for key, n in HISTORICAL.items())
            and all(counts[key] == 0 for key in ("TOP LEVELS FILLED", "BASELINE DOMAIN ADDED",
                                                 "BASELINE CELLS FILLED", "QC CELLS KEPT MISSING")))


def compare(paths, candidate_sha256, log_sha256):
    require(not any(k.startswith(("SLURM_", "SBATCH_")) for k in os.environ), "Local comparison only")
    pins = dict(bench.PINS, reference=REFERENCE, candidate=candidate_sha256, log=log_sha256)
    require(paths.keys() == pins.keys(), "Incomplete comparison inputs")
    before = identities(paths, pins)
    counts = bench.counters(paths["log"].read_text().splitlines())
    qc = qc_passed(counts)
    with ExitStack() as stack:
        datasets = [stack.enter_context(nc.Dataset(paths[k], "r"))
                    for k in ("baseline", "anomaly", "reference", "candidate")]
        check_grid(datasets)
        base, delta, reference, candidate = datasets
        review = metadata(*datasets)
        result = compare_planes(base, reference, candidate)
    require(identities(paths, pins) == before, "Input identities changed")
    passed = result["exact_on_support"] and qc and not review["candidate_issues"]
    return dict(result, mode="cellwise", sha256=pins, counters=counts, qc_passed=qc, metadata=review,
                comparison_passed=passed, status="WITHHELD", scientific_approval=False, publication=False)


def receipts(root, pin):
    """Read the exact reviewed evidence bytes without importing private code."""
    manifest = (root / "evidence.json").read_bytes()
    require(sha256(manifest).hexdigest() == pin, "Unknown evidence manifest")
    records = {}
    for name, expected in json.loads(manifest).items():
        data = (root / name).read_bytes()
        require(sha256(data).hexdigest() == expected, f"Changed receipt {name}")
        records[name] = data
    return records


def review_receipts(full, diagnostic):
    """Reconcile the two specific jobs. Never upgrade an incomplete comparison."""
    original = receipts(full, "44e2d6aa38418e311d084b5b08eb95554ba291a44d7d0a0b911ef878e5337196")
    trace = receipts(diagnostic, "595cec52ec8292de1a93754b9edfbc6ef6adac6656dbe3f53566f23a136d57ef")
    report = json.loads(original["comparison.json"])
    result = json.loads(original["result.json"])
    inputs = json.loads(trace["before.json"])
    require(inputs["digests"] == result["sources"] == dict(
        whole_baseline=bench.PINS["baseline"], whole_delta=bench.PINS["anomaly"], whole_reference=REFERENCE)
        and inputs["retained"] == result["candidate"], "Unrelated comparisons")
    wet = json.loads(trace["calculation/original/trace.json"])["wet"]
    require(wet == json.loads(trace["calculation/optimized/trace.json"])["wet"]
            and len(wet) == len(report["by_depth"]) == 50, "Incomplete baseline counts")
    bottom = json.loads(trace["bottom.json"])
    fields = bottom["fields"]
    require(bottom["depth"] == EMPTY_DEPTH and fields["baseline"]["valid"] == wet[EMPTY_INDEX]
            and fields["baseline"]["missing"] == 3601 * 7200, "Unexpected bottom record")
    diagnosis = json.loads(trace["diagnosis.json"])
    verified = {EMPTY_INDEX: fields["baseline"] == fields["historical"] == fields["retained"],
                diagnosis["level"]: diagnosis["baseline_mask_changes"] == 0}
    coverage = {}
    for z, row in enumerate(report["by_depth"]):
        require(row["index"] == z and row["valid"] + row["missing"] == 3601 * 7200
                and row["mask_changes"] == 0 and row["valid"] == wet[z], "Inconsistent depth evidence")
        coverage[z] = coverage_status(z, wet[z], verified.get(z))
    counts = bench.counters(original["worker.log"].decode().splitlines())
    return dict(mode="receipts only", jobs=[1379411, 1379472], by_depth=coverage,
                baseline_count_matches=len(wet), baseline_mask_indices=sorted(verified),
                coverage_passed=None, comparison_passed=False, status="WITHHELD",
                historical_numerical=report["numerical"], totals=report["totals"], max_abs=report["max_abs"],
                atol=report["atol"], rtol=report["rtol"], metadata=report["metadata"],
                qc_passed=qc_passed(counts), scientific_approval=False, publication=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_subparsers(dest="mode", required=True)
    saved = modes.add_parser("receipts", help="Review the saved jobs without opening grids", allow_abbrev=False)
    saved.add_argument("--full", type=Path, required=True)
    saved.add_argument("--diagnostic", type=Path, required=True)
    files = modes.add_parser("files", help="Verify complete private grids and worker log", allow_abbrev=False)
    for name in ("baseline", "anomaly", "reference", "candidate", "log"):
        files.add_argument("--" + name, type=Path, required=True)
    files.add_argument("--candidate-sha256", required=True)
    files.add_argument("--log-sha256", required=True)
    args = vars(parser.parse_args())
    if args.pop("mode") == "receipts":
        result = review_receipts(**args)
    else:
        candidate_pin = args.pop("candidate_sha256")
        log_pin = args.pop("log_sha256")
        result = compare(args, candidate_pin, log_pin)
    print(json.dumps(result, allow_nan=False, indent=2))
    return 0 if result["comparison_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
