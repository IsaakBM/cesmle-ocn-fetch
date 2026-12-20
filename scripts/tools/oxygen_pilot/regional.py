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
NODE = "hpc-13.grit.ucsb.edu"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def check_separation(records, queue, own_job):
    """Only allow the known pilot to overlap, with all its active tasks fenced off."""
    tasks = {}
    for line in records.splitlines():
        job, name, state, code = line.split("|")
        require(job not in tasks and name == "pilot245" and code == "0:0" and
                state in {"COMPLETED", "PENDING", "RUNNING"}, f"Unexpected array status: {line}")
        tasks[job] = state
    require(set(tasks) == {f"{ARRAY}_{i}" for i in range(TASKS)}, "Incomplete array accounting")
    live = set()
    found_self = False
    for line in queue.splitlines():
        job, name, state, nodes, excluded = line.split("|")
        if job == own_job:
            require(state == "RUNNING" and nodes == NODE and name == "o2-regional",
                    "Expected the single-node oxygen allocation on hpc-13")
            found_self = True
        elif job in tasks:
            require(name == "pilot245" and NODE in excluded.split(",") and
                    (state == "PENDING" or (state == "RUNNING" and nodes and NODE not in nodes)),
                    f"Seasonal isolation failed: {line}")
            live.add(job)
        else:
            require(name not in {"o2-regional", "pilot245"} and "season" not in name.lower()
                    and not name.startswith(("add_anom", "delta_", "verify_ssp245")),
                    f"Other downscaling work requires review: {line}")
    require(found_self, "Oxygen job missing from Slurm queue")
    require(live == {j for j, state in tasks.items() if state != "COMPLETED"},
            "Queue and accounting disagree on active array tasks")
    print(f"Verified {NODE} isolation from {len(live)} active array tasks", flush=True)


def command(*args):
    return subprocess.check_output(args, text=True, timeout=45).strip()


def check_allocation():
    require(os.environ.get("SLURM_JOB_ID") and os.environ.get("SLURM_SUBMIT_DIR"),
            "Execution requires a dedicated Slurm allocation")
    require(command("git", "-C", str(ROOT), "branch", "--show-current") ==
            "codex/oxygen-correction-pilot", "Use an isolated oxygen correction checkout")
    require(not command("git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"),
            "Tracked changes in validation checkout")
    require(command("hostname", "-f") == NODE and Path(os.environ["SLURM_SUBMIT_DIR"]).resolve() == ROOT,
            "Dedicated oxygen checkout on hpc-13 required")
    records = command("sacct", "--array", "-nPX", "-j", ARRAY, "-o", "JobID%40,JobName%40,State,ExitCode")
    active = command("squeue", "-r", "-h", "-u", command("id", "-un"), "-o", "%i|%j|%T|%N|%x")
    check_separation(records, active, os.environ["SLURM_JOB_ID"])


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
        unsupported = ds.o2_change_source.values[0] == -1
        depth = base.depth.values
        coords = {k: base[k].values for k in ("lat", "lon")}
    np.testing.assert_array_equal(np.isnan(h), np.isnan(d))
    wet = np.isfinite(b)
    np.testing.assert_array_equal(np.isnan(d[wet]), unsupported[wet])
    # Independent form limits absolute losses to the proportional loss.
    ratio = np.divide(b, h, out=np.ones_like(b), where=h > 0)
    expected = b + np.where(d < 0, d*np.minimum(1, ratio), d)
    flag = np.where(wet & ~unsupported, (d < 0) & (ratio < 1), np.nan)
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
                    ds.o2.oxygen_transfer_method == "limited_fractional_decline" and
                    ds.o2.oxygen_ensemble_support == "exclude_missing_change", str(path))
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
        ("ANOMALY CELLS FILLED", "ANOMALY FORCE FILLED", "ANOMALY FALLBACK ZERO",
         "OXYGEN NO DONOR", "TOP LEVELS FILLED"))}
    require(counts["ANOMALY FALLBACK ZERO"] == 0, "Unexpected zero fallback")
    require(counts["OXYGEN NO DONOR"] == unsupported.sum(), "Missing-change count mismatch")
    counts["UNPAIRED MODEL CELLS"] = unpaired
    return counts


def run(sb5, root, region=REGION, levels=50, *, support_pilot=False):
    start = time.monotonic()
    inputs = inventory(sb5, region, levels)
    (root/"inputs.json").write_text(json.dumps(inputs, indent=2))
    print("Staging regional input slices", flush=True)
    fine, coarse = stage(root, region, inputs)
    report = dict(region=region, levels=levels, scenario=SCENARIO, window=WINDOW,
                  job=os.getenv("SLURM_JOB_ID"), revision=command("git", "-C", str(ROOT), "rev-parse", "HEAD"),
                  models={}, staging_seconds=time.monotonic()-start)
    rows, source_rows = [], []
    if support_pilot:
        import support
    report["ensemble_policy"] = "exclude unreachable changes at all depths"
    for model in MODELS:
        t0 = time.monotonic()
        print("Starting", model, flush=True)
        products = downscale(root, model, fine, coarse, "remapdis")
        counts = validate(root, model, products, coarse, rows)
        if support_pilot:
            support.compare_member(root, model, coarse, counts, source_rows)
            support.write_csv(root/"donors.csv", source_rows)
        report["models"][model] = dict(seconds=time.monotonic()-t0, padded_counts=counts)
        print(model, counts, flush=True)
    for resolution in ("0p05", "0p25"):
        ensemble(root, resolution)
        if support_pilot:
            support.compare(root, resolution, 20 if resolution == "0p05" else 4)
    require(inputs == inventory(sb5, region, levels), "Source metadata changed during run")
    with (root/"by_depth.csv").open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    report["elapsed_seconds"] = time.monotonic()-start
    report["max_rss_kib"] = {name: resource.getrusage(who).ru_maxrss/(1024 if sys.platform == "darwin" else 1)
                             for name, who in (("driver", resource.RUSAGE_SELF), ("largest_child", resource.RUSAGE_CHILDREN))}
    report["review_fallback"] = any(m["padded_counts"]["OXYGEN NO DONOR"]
                                    for m in report["models"].values())
    (root/"summary.json").write_text(json.dumps(report, indent=2))
    print("Checks complete. Review diagnostics in", root, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true", help="requires a separate Slurm job")
    parser.add_argument("--support-pilot", action="store_true",
                        help="compare with prior baseline carry-forward and audit shallow donors")
    args = parser.parse_args()
    if not args.execute:
        print(json.dumps(inventory(SB5, REGION), indent=2))
        return
    require(__debug__, "Validation requires Python assertions")
    check_allocation()
    job = os.environ["SLURM_JOB_ID"]
    require(job.isdecimal() and ROOT.is_relative_to(Path.home().resolve()) and
            not ROOT.is_relative_to(SB5.resolve()), "Use a private checkout under HOME")
    scratch = Path("/tmp")
    require(command("findmnt", "-n", "-o", "FSTYPE", "-T", str(scratch)) in {"ext4", "xfs"}
            and shutil.disk_usage(scratch).free >= 16*1024**3, "Need 16 GiB free on local disk")
    out = ROOT/f"validation-{job}"
    out.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix=f"oxygen-{job}-", dir=scratch) as tmp:
        root = Path(tmp)
        os.environ["TMPDIR"] = tmp
        print("Local scratch", root, "private results", out, flush=True)
        try:
            run(SB5, root, support_pilot=args.support_pilot)
        finally:
            for src in root.rglob("*"):
                if src.is_file() and src.suffix in {".log", ".json", ".csv", ".txt"}:
                    dest = out/src.relative_to(root)
                    dest.parent.mkdir(exist_ok=True, parents=True)
                    shutil.copyfile(src, dest)
        # Keep final regional NetCDFs only, without the worker scratch trees.
        shutil.copytree(root/"products", out/"products")
        (out/"COMPLETE").write_text(job+"\n")
    print("Validated and saved", out, flush=True)


if __name__ == "__main__":
    main()
