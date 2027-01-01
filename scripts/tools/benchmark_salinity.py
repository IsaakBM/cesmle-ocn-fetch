#!/usr/bin/env python3
# ==============================================================================
#  Compare original and optimized coastal addition on the same salinity subset
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. No scientific approval or publication.
#
#  python3 -IB scripts/tools/benchmark_salinity.py --synthetic --destination "$PRIVATE/new"
#  Read the pinned worker and fabricated or explicitly selected local inputs.
#  Write a new private directory of NetCDF subsets, logs and comparison records.
#  See docs/salinity_benchmark.md for the restricted tile and acceptance criteria.
# ==============================================================================

"""Time complete local worker processes, alternating order across matched pairs."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import sys
import tempfile
import time

import netCDF4 as nc
import numpy as np
import xarray as xr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib import salinity_coastal as coastal


# ==============================================================================
#  1. Fix the inputs, settings and comparison rules before running either arm
# ==============================================================================

PINS = {
    "baseline": "61a509fe295e8a7cb789f149453bd12899f3970c63878cd968c44df3d8a1ce09",
    "anomaly": "ed18a26d1ca55cb18f72dba36144085664e1c2415735a6cbcbe7990100dcf3be",
}
AXES = ("time", "depth", "lat", "lon")
SHAPE = (1, 50, 3601, 7200)
COUNTERS = (
    "ANOMALY CELLS FILLED", "ANOMALY FORCE FILLED", "ANOMALY FALLBACK ZERO",
    "TOP ANOMALY FILLED", "OUTPUT BELOW CLIPPED", "OUTPUT ABOVE CLIPPED",
    "BASELINE DOMAIN ADDED", "BASELINE CELLS FILLED", "FORCE FILL MAX WAVE",
    "FIRST VALID INDEX", "TOP LEVELS FILLED", "QC CELLS KEPT MISSING",
)
SETTINGS = dict(
    VAR="so", CLIMATOLOGY_MODE="whole", ANOMALY_MODE="additive",
    BASELINE_FILE="../baseline.nc", ANOMALY_FILE="../anomaly.nc",
    BASELINE_TAG="2006-2014", FUTURE_TAG="2050-2060",
    ADD_SCRATCH_ROOT="", COASTAL_MASK_FILE="", COASTAL_MASK_VAR="",
    DATASET_LABEL="ipcc_esgf_IPSL-CM6A-LR_ssp245_r1i1p1f1_to_glorys",
    OUTPUT_TIME_START="2050-01-01", OUTPUT_TIME_END="2060-12-31",
    OUT_DIR="result", TMP_DIR="scratch", OUT_PREFIX="so_subset", OUT_SUFFIX="downscaled",
    WRITE_NATIVE_OUTPUT="yes", WRITE_FILLED_ANOM="no", REGRID_OUTPUT="no",
    REMAP_ANOMALY_TO_BASELINE="no", COASTAL_FILL="yes",
    COASTAL_FILL_METHOD="distance_weighted", COASTAL_FILL_MAX_STEPS="12",
    COASTAL_FILL_WEIGHT_POWER="2.0", COASTAL_FILL_MIN_DONORS="4",
    COASTAL_FILL_REQUIRE_COMPLETE="yes", COASTAL_FILL_COMPLETE_FALLBACK_VALUE="0",
    FILL_TOP_MISSING="yes", FILL_TOP_MISSING_ANOMALY="yes", FILL_BASELINE_COASTAL_GAPS="no",
    OUTPUT_BOUNDS_SPEC="mlotst:0: siconc:0:1 so:0:", ANOMALY_SCALE_SPEC="siconc:0.01",
)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    h = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024**2), b""):
            h.update(block)
    return h.hexdigest()


def save(path, record):
    with path.open("x") as stream:
        json.dump(record, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")


def counters(lines):
    values = {}
    for line in lines:
        name, _, value = line.partition(":")
        name, value = name.strip(), value.strip()
        if name in COUNTERS:
            require(name not in values and value.isascii() and value.isdigit(), f"Invalid {name}")
            values[name] = int(value)
    require(values.keys() == set(COUNTERS), "Incomplete diagnostics")
    return values


# ==============================================================================
#  2. Preserve every depth and the same horizontal boundary for both programs
# ==============================================================================

def synthetic(root):
    """A fabricated 0.05 degree grid with a coastline and a disconnected basin."""
    levels, height, width = 50, 64, 96
    z, y, x = np.indices((levels, height, width))
    base = 34 + z / 100 + y / 200 + x / 1000
    delta = np.sin(x / 11) * 0.4 - y / 80 + z / 100
    base[(x < 4 + y % 4) | ((x >= 73) & (x <= 86)) | ((z < 2) & (x == 12))] = np.nan
    delta[(x < 10 + y % 4) | (x > 86)] = np.nan
    # A wide gap survives the 12-cell search. Only some shallow holes have
    # a donor below. The isolated basin always needs the zero-change fallback.
    delta[(x >= 30) & (x < 62) & (y >= 13) & (y < 51) & ((z < 2) | (x < 61))] = np.nan
    delta[0, 5, 21] = -40
    delta[1, 5, 21] = 0
    for role, data in (("baseline", base), ("anomaly", delta)):
        with nc.Dataset(root / (role + ".nc"), "w", clobber=False) as ds:
            for axis, values, units in (
                ("time", [0], "days since 2010-07-02" if role == "baseline" else "days since 2055-07-02"),
                ("depth", np.geomspace(0.5, 5000, levels), "m"),
                ("lat", -18 + 0.05 * np.arange(height), "degrees_north"),
                ("lon", 37 + 0.05 * np.arange(width), "degrees_east"),
            ):
                ds.createDimension(axis, len(values))
                v = ds.createVariable(axis, "f8", (axis,))
                v.units = units
                v[:] = values
            ds["depth"].positive = "down"
            ds["time"].calendar = "proleptic_gregorian"
            field = ds.createVariable("so", "f4", AXES, fill_value=np.nan)
            field.units = "1e-3" if role == "baseline" else "0.001"
            field[0] = data


def subset(source, target, tile, pin):
    """Copy raw values, masks and metadata without decoding or repairing time."""
    y, x, height, width = tile
    require(0 <= y <= SHAPE[2] - height and 0 <= x <= SHAPE[3] - width
            and 26 <= height <= 256 and 26 <= width <= 256, "Invalid bounded tile")
    require(source.is_file() and source.resolve(strict=True) == source and digest(source) == pin,
            "Wrong whole-period source")
    bounds = dict(lat=slice(y, y + height), lon=slice(x, x + width))
    with nc.Dataset(source) as src, nc.Dataset(target, "w", clobber=False) as dst:
        require(src["so"].dimensions == AXES and src["so"].shape == SHAPE and not src.groups,
                "Unexpected parent grid")
        dst.setncatts(src.__dict__)
        for name, dim in src.dimensions.items():
            size = len(range(len(dim))[bounds.get(name, slice(None))])
            dst.createDimension(name, size)
        for name, field in src.variables.items():
            attrs = field.__dict__.copy()
            out = dst.createVariable(name, field.dtype, field.dimensions,
                                     fill_value=attrs.pop("_FillValue", None))
            out.setncatts(attrs)
            field.set_auto_maskandscale(False)
            out.set_auto_maskandscale(False)
            key = tuple(bounds.get(axis, slice(None)) for axis in field.dimensions)
            raw = field[key]
            out[...] = raw
            np.testing.assert_array_equal(out[...], raw)
    require(digest(source) == pin, "Parent changed during extraction")


# ==============================================================================
#  3. Use the original shell worker in a fresh local directory for each run
# ==============================================================================

def run(folder, program):
    folder.mkdir(mode=0o700)
    python = Path(sys.executable).parent / "python3"
    require(python.samefile(sys.executable), "Expected the same Python interpreter")
    env = dict(SETTINGS, PATH=str(python.parent) + ":/usr/bin:/bin", HOME=str(folder),
               TMPDIR=str(folder), PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1",
               PYTHONUNBUFFERED="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1",
               NUMEXPR_NUM_THREADS="1", VECLIB_MAXIMUM_THREADS="1", LC_ALL="C")
    # The shell expands only fixed relative paths in its Python here-document.
    # No submission script, inherited shell startup or external worker settings.
    with tempfile.TemporaryFile(dir=folder) as script, (folder / "worker.log").open("x") as log, \
            (folder / "progress.log").open("x") as progress:
        script.write(program)
        script.seek(0)
        start = time.perf_counter()
        with subprocess.Popen(["/bin/bash", "-s"], cwd=folder, env=env, stdin=script,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as child:
            for raw in child.stdout:
                line = raw.decode()
                log.write(line)
                log.flush()
                if line.startswith(("[STEP", "[DEPTH]", "[DONE")):
                    message = f"{folder.name} {time.perf_counter() - start:.6f}s {line.strip()}"
                    print(message, file=progress, flush=True)
                    if not line.startswith("[DEPTH]") or int(line.split()[2]) % 10 == 0:
                        print(message, file=sys.stderr, flush=True)
        elapsed = time.perf_counter() - start
    require(child.returncode == 0, f"Worker failed. Inspect {log.name}")
    path = folder / "result/so_subset_downscaled_2050-2060.nc"
    counts = counters(Path(log.name).read_text().splitlines())
    return path, dict(seconds=elapsed, counters=counts, output_sha256=digest(path),
                      log_sha256=digest(Path(log.name)))


# ==============================================================================
#  4. Reopen both products and require exact coordinates, masks and values
# ==============================================================================

def same_values(left, right, name):
    a, b = np.ma.asarray(left), np.ma.asarray(right)
    mask = np.ma.getmaskarray(a)
    require(np.array_equal(mask, np.ma.getmaskarray(b)), f"Different mask for {name}")
    values = a.data[~mask]
    require(np.isfinite(values).all() and np.array_equal(values, b.data[~mask]),
            f"Non-finite or changed values for {name}")
    return int(values.size)


def compare(baseline, original, optimized):
    with nc.Dataset(baseline) as src, nc.Dataset(original) as left, nc.Dataset(optimized) as right:
        require(left["so"].units == src["so"].units
                and left["so"].anomaly_apply_formula == "baseline + anomaly"
                and left["so"].output_bounds_applied == "lower=0.0, upper=None",
                "Unexpected salinity metadata")
        require(left.variables.keys() == right.variables.keys()
                and left["so"].dimensions == right["so"].dimensions == AXES, "Changed output fields")
        require(left["so"].shape == src["so"].shape, "Wrong salinity grid")
        for dim in AXES[1:]:
            require(same_values(src[dim][:], left[dim][:], dim) == src[dim].size, "Missing coordinate")
        require(left["time"].climatology == "time_bnds" and left["time_bnds"].shape == (1, 2),
                "Missing output bounds")
        for name in [None, *left.variables]:
            a, b = (left, right) if name is None else (left[name], right[name])
            require(set(a.ncattrs()) == set(b.ncattrs()), f"Changed attributes for {name}")
            for key in a.ncattrs():
                np.testing.assert_array_equal(a.getncattr(key), b.getncattr(key), err_msg=f"{name} {key}")
            if name is not None:
                require(a.dimensions == b.dimensions and a.dtype == b.dtype, f"Changed schema for {name}")
                count = same_values(a[...], b[...], name)
                if name == "so":
                    require(count and np.ma.min(a[...]) >= 0, "No valid or negative output")
                    summary = dict(valid=count, missing=int(a.size - count), shape=list(a.shape))
        return summary


def benchmark(destination, pairs, sources=None, tile=None):
    require(not any(k.startswith(("SLURM_", "SBATCH_")) for k in os.environ), "Local benchmark only")
    require(sources is None or set(sources) == set(PINS), "Need both salinity parent files")
    require(1 <= pairs <= 10 and (sources is None) == (tile is None), "Invalid comparison request")
    root = destination
    require(root.is_absolute() and root.name not in ("", "..")
            and root.parent.resolve(strict=True) == root.parent
            and root.parent.stat().st_uid == os.getuid() and not root.parent.stat().st_mode & 0o077,
            "Use a new directory under an owned private parent")
    root.mkdir(mode=0o700)
    if tile is None:
        synthetic(root)
    else:
        for role, pin in PINS.items():
            subset(sources[role], root / (role + ".nc"), tile, pin)

    return _measure(root, pairs, tile)


def _measure(root, pairs, tile):
    """Time an already prepared private pair. Admission belongs to the caller."""
    programs = coastal.programs()
    require(1 <= pairs <= 10 and root.is_absolute() and root.resolve(strict=True) == root
            and root.stat().st_uid == os.getuid() and not root.stat().st_mode & 0o077,
            "Expected a private benchmark directory")
    expected = (64, 96) if tile is None else tuple(tile[2:])
    require(len(expected) == 2 and all(26 <= side <= 256 for side in expected), "Unbounded subset")
    for role in PINS:
        path = root / (role + ".nc")
        require(path.resolve(strict=True) == path and path.is_file(), "Redirected input")
        with nc.Dataset(path) as ds:
            require(ds["so"].dimensions == AXES and ds["so"].shape == (1, 50, *expected),
                    "Wrong salinity subset shape")

    def inputs():
        return {role: digest(root / (role + ".nc")) for role in PINS}

    pins = inputs()
    order = list(programs)
    plan = dict(scope="synthetic" if tile is None else "cropped parent comparison",
                tile=tile, parent_sha256=PINS if tile is not None else None, subset_sha256=pins,
                worker_revision=coastal.REVISION, pilot_revision=coastal.PILOT,
                programs={k: sha256(v).hexdigest() for k, v in programs.items()},
                module=digest(Path(coastal.__file__)), benchmark=digest(Path(__file__)),
                settings=SETTINGS, counters=COUNTERS, atol=0, rtol=0,
                order=[order if i % 2 == 0 else order[::-1] for i in range(pairs)],
                machine=platform.machine(), system=platform.system(), python=platform.python_version(),
                numpy=np.__version__, xarray=xr.__version__, netcdf4=nc.__version__,
                scientific_approval=False, publication=False)
    save(root / "plan.json", plan)
    plan_pin = digest(root / "plan.json")
    results = []
    reference = None
    for index, arms in enumerate(plan["order"]):
        outputs, pair = {}, {}
        for arm in arms:
            require(inputs() == pins, "Changed subset")
            folder = root / f"{index + 1:02d}-{arm}"
            outputs[arm], pair[arm] = run(folder, programs[arm])
            require(inputs() == pins, "Changed subset")
            save(folder / "run.json", pair[arm])
        require(pair["original"]["counters"] == pair["optimized"]["counters"], "Counter mismatch")
        if tile is None:
            observed = pair["original"]["counters"]
            require(observed["ANOMALY FALLBACK ZERO"] == 50 * 64 * 9
                    and observed["OUTPUT BELOW CLIPPED"] == 1 and observed["OUTPUT ABOVE CLIPPED"] == 0
                    and all(observed[key] > 0 for key in ("ANOMALY CELLS FILLED", "ANOMALY FORCE FILLED",
                                                         "TOP ANOMALY FILLED", "TOP LEVELS FILLED")),
                    "Incomplete synthetic coverage")
        grid = compare(root / "baseline.nc", outputs["original"], outputs["optimized"])
        if reference:
            require(pair["original"]["counters"] == results[0]["original"]["counters"], "Counter drift")
            compare(root / "baseline.nc", reference, outputs["original"])
        else:
            reference = outputs["original"]
        results.append(pair)
    require(digest(Path(coastal.__file__)) == plan["module"] and digest(Path(__file__)) == plan["benchmark"]
            and coastal.programs() == programs, "Benchmark code changed")
    for index, pair in enumerate(results, 1):
        for arm, row in pair.items():
            folder = root / f"{index:02d}-{arm}"
            require(digest(folder / "result/so_subset_downscaled_2050-2060.nc") == row["output_sha256"]
                    and digest(folder / "worker.log") == row["log_sha256"], "Run evidence changed")
    times = {arm: median(row[arm]["seconds"] for row in results) for arm in programs}
    require(digest(root / "plan.json") == plan_pin and inputs() == pins, "Comparison evidence changed")
    report = dict(plan_sha256=plan_pin, scope=plan["scope"], pairs=results,
                  median_seconds=times, elapsed_reduction_pct=100 * (1 - times["optimized"] / times["original"]),
                  grid=grid, exact=True, scientific_approval=False, publication=False)
    save(root / "comparison.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--pairs", type=int, default=2)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--synthetic", action="store_true")
    group.add_argument("--tile", nargs=4, type=int, metavar=("Y", "X", "HEIGHT", "WIDTH"))
    for role in PINS:
        parser.add_argument("--" + role, type=Path)
    args = parser.parse_args()
    sources = {key: getattr(args, key) for key in PINS}
    if any(bool(v) == args.synthetic for v in sources.values()):
        parser.error("Supply both parent paths with --tile only")
    report = benchmark(args.destination, args.pairs, None if args.synthetic else sources, args.tile)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
