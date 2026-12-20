"""Read-only inventory by default. Run only inside a separately allocated validation job."""
import argparse
import csv
import json
import os
from pathlib import Path
import resource
import shutil
import subprocess
import sys
import tempfile
import time

import netCDF4 as nc
import numpy as np
import xarray as xr

from run_subset import DIMS, FLAG, MODELS, ROOT, SCENARIO, WINDOW, downscale, ensemble
from sample import MODELS as MEMBERS

SB5 = Path("/home/SB5")
HIST = "2006-2014"
REGION = (-94, -74, -19, 3)  # centre limits, west/east/south/north
ARRAY = "1365180"
TASKS = 12


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def completed(records):
    """Reject missing, pending, repeated, failed and compressed array records."""
    rows = [line.split("|") for line in records.splitlines() if line.strip()]
    return (len(rows) == TASKS and
            {tuple(row) for row in rows} ==
            {(f"{ARRAY}_{i}", "pilot245", "COMPLETED", "0:0") for i in range(TASKS)})


def command(*args):
    return subprocess.check_output(args, text=True, timeout=45).strip()


def check_allocation():
    require(os.environ.get("SLURM_JOB_ID") and os.environ.get("SLURM_SUBMIT_DIR"),
            "Execution requires a dedicated Slurm allocation")
    require(command("git", "-C", str(ROOT), "branch", "--show-current") ==
            "codex/oxygen-correction-pilot", "Use an isolated oxygen correction checkout")
    require(not command("git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"),
            "Tracked changes in validation checkout")
    records = command("sacct", "-nPX", "-j", ARRAY, "-o", "JobID%40,JobName%40,State,ExitCode")
    require(completed(records), f"Array {ARRAY} needs all {TASKS} successful tasks")
    active = command("squeue", "-h", "-u", command("id", "-un"), "-o", "%A|%j")
    for line in active.splitlines():
        job, name = line.split("|", 1)
        if job != os.environ["SLURM_JOB_ID"]:
            require(not (name == "pilot245" or "season" in name.lower() or
                         name.startswith(("add_anom", "delta_", "verify_ssp245"))),
                    f"Downscaling work is still queued or running: {line}")


def sources(sb5):
    r = sb5/"reanalysis"
    yield ("o2.nc", r/"global_ocean_biogeochemistry_hindcast/monthly_0p05_glorys_coast/o2/clim_windows"
           /f"global_ocean_biogeochemistry_hindcast_o2_clim_{HIST}_grid_0p05_global.nc", "o2", HIST, 20)
    yield ("thetao.nc", r/"glorys12v1/monthly_0p05/thetao/clim_windows"
           /f"glorys12v1_thetao_clim_{HIST}.nc", "thetao", HIST, 20)
    for model in MODELS:
        member = MEMBERS[model]
        for name, scenario, window in (("historical", "historical", HIST), ("future", SCENARIO, WINDOW)):
            folder = sb5/"ipcc_esgf/monthly_1deg"/model/member/scenario/"o2/clim_windows"
            path = folder/f"ipcc_esgf_{model}_{scenario}_{member}_o2_clim_{window}.nc"
            yield f"{model}/{name}.nc", path, "o2", window, 1


def axes(region, rate):
    west, east, south, north = region
    # Leave a degree for coastal fill and a second model row/column for interpolation.
    pad = 2 if rate == 1 else 1
    return {name: np.arange((low-pad)*rate, (high+pad)*rate+1)/rate
            for name, low, high in (("lon", west, east), ("lat", south, north))}


def inventory(sb5, region, levels=50):
    """Read only coordinates and headers. Fail before staging any slab."""
    result = {}
    depths = None
    for target, path, name, window, rate in sources(sb5):
        with nc.Dataset(path) as ds:
            field = ds[name]
            require(field.dimensions == DIMS and field.shape[:2] == (1, levels), f"Dimensions: {path}")
            if name == "o2":
                expected = "mol m-3" if rate == 1 else "mmol m-3"
                require(field.units == expected, f"Units: {path}")
            z = np.asarray(ds["depth"][:])
            require(ds["depth"].units == "m" and ds["depth"].positive == "down" and
                    np.isfinite(z).all() and (np.diff(z) > 0).all(), f"Depth coordinate: {path}")
            if depths is None:
                depths = z
            np.testing.assert_array_equal(z, depths, err_msg=str(path))
            t = ds["time"]
            year = nc.num2date(t[0], t.units, getattr(t, "calendar", "standard")).year
            start, end = window.split("-")
            require(int(start) <= year <= int(end), f"Time outside {window}: {path}")
            for key, date in (("start", start+"-01-01"), ("end", end+"-12-31")):
                require(getattr(ds, "climatology_window_"+key, date) == date, f"Window: {path}")
            slices = {}
            for axis, expected in axes(region, rate).items():
                coord = ds[axis][:]
                i = int(np.argmin(abs(coord-expected[0])))
                np.testing.assert_allclose(coord[i:i+len(expected)], expected, rtol=0, atol=1e-8,
                                           err_msg=f"{axis} on {path}")
                slices[axis] = [i, i+len(expected)]
        info = path.stat()
        result[target] = dict(path=str(path), size=info.st_size, mtime_ns=info.st_mtime_ns,
                              window=window, rate=rate, slices=slices)
    return result


def stage(root, region, inputs):
    grids = []
    for rate in (20, 4):
        coords = axes(region, rate)
        grid = root/f"grid_{1/rate}.txt"
        lines = ["gridtype = lonlat"]
        for axis, key in (("x", "lon"), ("y", "lat")):
            lines.extend([f"{axis}first = {coords[key][0]}", f"{axis}inc = {1/rate}",
                          f"{axis}size = {len(coords[key])}"])
        grid.write_text("\n".join(lines)+"\n")
        grids.append(grid)
    template = root/"fine_grid.nc"
    subprocess.run(["cdo", "-s", "-f", "nc4", f"const,0,{grids[0]}", template], check=True)
    with xr.open_dataset(template) as ds:
        fine = {k: ds[k].values for k in ("lat", "lon")}
    for relative, info in inputs.items():
        dest = root/relative
        dest.parent.mkdir(exist_ok=True)
        with xr.open_dataset(info["path"], decode_times=False) as source:
            part = source.isel({k: slice(*bounds) for k, bounds in info["slices"].items()}).load()
            if info["rate"] == 20:
                # CDO builds local axes from a new origin. Only reconcile floating point noise.
                for key, coord in fine.items():
                    np.testing.assert_allclose(part[key].values, coord, rtol=0, atol=1e-8)
                    part = part.assign_coords({key: (key, coord, part[key].attrs)})
            part.drop_encoding().to_netcdf(dest)
    return grids


def validate(root, model, products, coarse, rows):
    """Check the complete tile, then report diagnostics inside the unpadded area."""
    work = root/model
    delta, = (work/"delta").glob("*.nc")
    with (xr.open_dataset(work/"historical.nc") as hist, xr.open_dataset(work/"future.nc") as future,
          xr.open_dataset(delta) as pair):
        old, new = hist.o2.values, future.o2.values
        both = np.isfinite(old) & np.isfinite(new)
        np.testing.assert_allclose(pair.o2.values, new-old, rtol=1e-6, atol=1e-8)
        np.testing.assert_allclose(pair.o2_model_historical.values, np.where(both, old, np.nan))
        unpaired = int(np.count_nonzero(np.isfinite(old) != np.isfinite(new)))
    filled, = (work/"filled").glob("*.nc")
    with xr.open_dataset(filled) as ds, xr.open_dataset(root/"o2.nc") as base:
        b = base.o2.values[0].astype(float)
        h = ds.o2_model_historical_filled.values[0].astype(float)*1000
        d = ds.o2_filled.values[0].astype(float)*1000
        missing = np.isnan(ds.o2.values[0])
        depth = base.depth.values
        coords = {k: base[k].values for k in ("lat", "lon")}
    np.testing.assert_array_equal(np.isnan(h), np.isnan(d))
    wet = np.isfinite(b)
    require(np.isfinite(d[wet]).all(), f"{model}: unfilled wet change")
    # Independent form limits absolute losses to the proportional loss.
    ratio = np.divide(b, h, out=np.ones_like(b), where=h > 0)
    expected = b + np.where(d < 0, d*np.minimum(1, ratio), d)
    flag = np.where(wet, (d < 0) & (ratio < 1), np.nan)
    # Mirror only leading missing layers, never interior gaps or dry columns.
    first = wet.argmax(axis=0)
    for k in range(len(depth)):
        y, x = np.where(first > k)
        expected[k, y, x] = expected[first[y, x], y, x]
        flag[k, y, x] = flag[first[y, x], y, x]
    for resolution, step in (("0p05", 1), ("0p25", 5)):
        path, = (products/resolution).glob("*.nc")
        if step == 5:
            control = work/"coarse_control.nc"
            subprocess.run(["cdo", "-s", f"remapdis,{coarse}", "-selname,o2", native, control],
                           check=True)
            with xr.open_dataset(control) as ds:
                ref = np.where(np.isfinite(expected[:, ::5, ::5]), ds.o2.values[0], np.nan)
        else:
            native, ref = path, expected
        with xr.open_dataset(path) as ds:
            a, flags = ds.o2.values[0], ds[FLAG].values[0]
            require(ds.o2.units == "mmol m-3" and ds.o2.oxygen_scale_factor == 1000 and
                    ds.o2.oxygen_transfer_method == "limited_fractional_decline", str(path))
            np.testing.assert_array_equal(ds.depth, depth)
            for axis in coords:
                np.testing.assert_allclose(ds[axis], coords[axis][::step], rtol=0, atol=1e-8)
            np.testing.assert_array_equal(ds[ds.time.attrs["climatology"]].values[0],
                                          np.array(["2090-01-01", "2100-12-31"], dtype="datetime64[D]"))
            valid = np.isfinite(a)
            require(valid.any() and not np.isinf(a).any() and (a[valid] >= 0).all(), str(path))
            np.testing.assert_array_equal(valid, np.isfinite(flags))
            require(np.isin(flags[valid], [0, 1]).all(), f"Invalid flags: {path}")
            np.testing.assert_allclose(a, ref, atol=2e-5, rtol=1e-6)
            if step == 1:
                np.testing.assert_array_equal(flags, flag)
            pad = 20//step
            for k, z in enumerate(depth):
                ix = (k, slice(pad, -pad), slice(pad, -pad))
                v = a[ix][valid[ix]]
                row = dict(model=model, resolution=resolution, depth_m=float(z), valid=v.size,
                           fractional=int(np.nansum(flags[ix])), zeros=int((v == 0).sum()),
                           minimum=float(v.min()) if v.size else "", maximum=float(v.max()) if v.size else "")
                if step == 1:
                    row.update(raw_negative=int((b[ix]+d[ix] < 0).sum()),
                               filled_change=int((wet[ix] & missing[ix]).sum()),
                               top_filled=int((valid[ix] & ~wet[ix]).sum()))
                rows.append(row)
    log = (work/"add.log").read_text().splitlines()
    counts = {line.split(":")[0].strip(): int(line.split(":")[1]) for line in log if line.startswith(
        ("ANOMALY CELLS FILLED", "ANOMALY FORCE FILLED", "ANOMALY FALLBACK ZERO", "TOP LEVELS FILLED"))}
    counts["UNPAIRED MODEL CELLS"] = unpaired
    return counts


def run(sb5, root, region=REGION, levels=50):
    start = time.monotonic()
    inputs = inventory(sb5, region, levels)
    (root/"inputs.json").write_text(json.dumps(inputs, indent=2))
    fine, coarse = stage(root, region, inputs)
    report = dict(region=region, levels=levels, scenario=SCENARIO, window=WINDOW,
                  job=os.getenv("SLURM_JOB_ID"), revision=command("git", "-C", str(ROOT), "rev-parse", "HEAD"),
                  models={}, staging_seconds=time.monotonic()-start)
    rows = []
    for model in MODELS:
        t0 = time.monotonic()
        products = downscale(root, model, fine, coarse, "remapdis")
        counts = validate(root, model, products, coarse, rows)
        report["models"][model] = dict(seconds=time.monotonic()-t0, padded_counts=counts)
        print(model, counts, flush=True)
    for resolution in ("0p05", "0p25"):
        ensemble(root, resolution)
    require(inputs == inventory(sb5, region, levels), "Source metadata changed during run")
    with (root/"by_depth.csv").open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    report["elapsed_seconds"] = time.monotonic()-start
    report["max_rss_kib"] = {name: resource.getrusage(who).ru_maxrss/(1024 if sys.platform == "darwin" else 1)
                             for name, who in (("driver", resource.RUSAGE_SELF), ("largest_child", resource.RUSAGE_CHILDREN))}
    report["review_fallback"] = any(m["padded_counts"]["ANOMALY FALLBACK ZERO"]
                                    for m in report["models"].values())
    (root/"summary.json").write_text(json.dumps(report, indent=2))
    print("Checks complete. Review diagnostics in", root, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true", help="requires a separate Slurm job")
    args = parser.parse_args()
    if not args.execute:
        print(json.dumps(inventory(SB5, REGION), indent=2))
        return
    require(__debug__, "Validation requires Python assertions")
    check_allocation()
    parent = (ROOT/"cache").resolve()
    require(parent.parent == ROOT and not parent.is_relative_to(SB5.resolve()),
            "Use private checkout storage")
    parent.mkdir(exist_ok=True)
    require(shutil.disk_usage(parent).free >= 16*1024**3, "Provide 16 GiB free for private outputs")
    root = Path(tempfile.mkdtemp(prefix="oxygen_regional_", dir=parent))
    print("Private run directory", root, flush=True)
    run(SB5, root)


if __name__ == "__main__":
    main()
