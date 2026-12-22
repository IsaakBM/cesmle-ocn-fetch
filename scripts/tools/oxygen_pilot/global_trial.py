"""One isolated whole-window oxygen trial. Without --execute only read metadata."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import resource
import shutil
import tempfile
import time

import netCDF4 as nc
import numpy as np

import regional as r
from run_subset import DIMS, FLAG, MODELS, ROOT, SCENARIO, TOOLS, WINDOW, downscale, worker
from support import member_file, stats, values, write_csv

BASE = "e2641ae24cf44812210eb719ea8d71608de9773a"
NODE = "hpc-11.grit.ucsb.edu"
SCRATCH = Path("/dev/shm")
DEST = r.SB5 / "tmp"
GIB = 1024**3
GRIDS = {
    "0p05": r.SB5 / "reanalysis/glorys12v1/monthly_0p05/grid_0p05_global.txt",
    "0p25": r.SB5 / "reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p25/grid_0p25_global.txt",
}


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024**2), b""):
            h.update(chunk)
    return h.hexdigest()


def inventory():
    """Reuse the regional unit/date/depth checks, then inspect every axis end to end."""
    records = r.inventory(r.SB5, r.REGION)
    r.require(len(records) == 12 and set(MODELS) == set(r.MEMBERS), "Unexpected membership")
    for name, info in records.items():
        rate = info["rate"]
        del info["slices"]
        with nc.Dataset(info["path"]) as ds:
            for axis, origin, count in (("lon", -180, 360*rate), ("lat", -90, 180*rate+1)):
                expected = origin + np.arange(count) * (1 / rate)
                np.testing.assert_allclose(ds[axis][:], expected, rtol=0, atol=1e-8)
            info["shape"] = [1, 50, 180*rate+1, 360*rate]
            var = ds["thetao" if name == "thetao.nc" else "o2"]
            r.require(list(var.shape) == info["shape"], f"Wrong global shape in {name}")
            info["dtype"] = str(var.dtype)
    for res, path in GRIDS.items():
        rate = 20 if res == "0p05" else 4
        grid = dict(line.replace(" ", "").split("=", 1) for line in path.read_text().splitlines() if "=" in line)
        want = dict(xfirst=-180, yfirst=-90, xinc=1/rate, yinc=1/rate, xsize=360*rate, ysize=180*rate+1)
        r.require(grid["gridtype"] == "lonlat" and all(float(grid[k]) == v for k, v in want.items()), str(path))
    return dict(revision=BASE, scenario=SCENARIO, window=WINDOW, historical=r.HIST, members=r.MEMBERS,
                inputs=records, grids={res: sha(path) for res, path in GRIDS.items()},
                harness={p.name: sha(p) for p in (Path(__file__), Path(__file__).with_suffix(".slurm.sh"))})


def check_queue(records, queue, job=None):
    # Require the exact completed array, including no duplicate accounting rows.
    expected = {f"{r.ARRAY}_{i}|pilot245|COMPLETED|0:0" for i in range(r.TASKS)}
    r.require(sorted(records.splitlines()) == sorted(expected), "Seasonal accounting incomplete or inconsistent")
    found = False
    for line in queue.splitlines():
        number, name, state, nodes = line.split("|")
        if number == job:
            r.require((name, state, nodes) == ("o2-global-trial", "RUNNING", NODE), "Wrong allocation")
            found = True
        else:
            r.require(not (number.startswith(r.ARRAY + "_") or "season" in name.lower()
                           or name.startswith(("pilot245", "add_anom", "delta_", "verify_ssp245",
                                               "o2-regional", "o2-global", "ens_", "organize_"))),
                      f"Conflicting work: {line}")
    r.require(job is None or found, "Allocation not visible")


def check_ready(job):
    r.require(__debug__, "Validation requires assertions")
    r.require(ROOT == Path.cwd().resolve() and ROOT.parent == Path.home().resolve()
              and ROOT.name.startswith("oxygen-global-") and ROOT.stat().st_mode & 0o077 == 0,
              "Use an owner-only trial checkout under HOME")
    r.require(r.command("git", "rev-parse", "HEAD") == BASE and
              r.command("git", "branch", "--show-current") == "codex/oxygen-correction-pilot" and
              not r.command("git", "status", "--porcelain", "--untracked-files=no"), "Wrong worker checkout")
    r.require(DEST.resolve() == DEST and DEST.is_dir() and os.access(DEST, os.W_OK)
              and shutil.disk_usage(DEST).free >= 160*GIB, "Insufficient private trial output space")
    for tool in ("bash", "cdo", "rsync"):
        r.require(shutil.which(tool), f"Missing {tool}")
    check_queue(r.command("sacct", "--array", "-nPX", "-j", r.ARRAY, "-o", "JobID%40,JobName%40,State,ExitCode"),
                r.command("squeue", "-rh", "-u", r.command("id", "-un"), "-o", "%i|%j|%T|%N"), job)
    if job is not None:
        env = os.environ
        r.require(job.isdecimal() and Path(env["SLURM_SUBMIT_DIR"]).resolve() == ROOT and
                  r.command("hostname", "-f") == NODE and env["SLURM_JOB_PARTITION"] == "grit_nodes"
                  and int(env["SLURM_MEM_PER_NODE"]) >= 512*1024 and int(env["SLURM_CPUS_PER_TASK"]) >= 2,
                  "Wrong Slurm allocation or submit directory")
        r.require(r.command("findmnt", "-n", "-o", "FSTYPE", "-T", str(SCRATCH)) == "tmpfs"
                  and shutil.disk_usage(SCRATCH).free >= 224*GIB,
                  "Need 224 GiB of free node-local tmpfs within the memory budget")


def stage(root, manifest):
    for name, info in manifest["inputs"].items():
        dest = root/name
        dest.parent.mkdir(exist_ok=True)
        shutil.copyfile(info["path"], dest)
        r.require(dest.stat().st_size == info["size"], f"Incomplete staged input: {name}")
    for res, path in GRIDS.items():
        dest = root/f"{res}.txt"
        shutil.copyfile(path, dest)
        r.require(sha(dest) == manifest["grids"][res], f"Grid changed for {res}")


def check_product(ds, field, base, step, member=False):
    var = ds[field]
    r.require(var.dimensions == DIMS and var.shape[0] == 1 and
              var.oxygen_ensemble_support == "exclude_missing_change", ds.filepath())
    if member:
        r.require(var.oxygen_transfer_method == "limited_fractional_decline"
                  and var.oxygen_scale_factor == 1000 and var.units == "mmol m-3", ds.filepath())
    else:
        r.require(FLAG not in ds.variables, ds.filepath())
    for axis, stride in (("depth", 1), ("lat", step), ("lon", step)):
        np.testing.assert_allclose(ds[axis][:], base[axis][::stride], rtol=0, atol=1e-6)
    t = ds["time"]
    b = ds[t.climatology]
    if not member:
        r.require(t.climatology == "time_bnds" and t.units == b.units and t.calendar == b.calendar,
                  "Noncanonical ensemble time")
    dates = [d.strftime("%Y-%m-%d") for v in (t, b)
             for d in nc.num2date(v[:].ravel(), v.units, v.calendar)]
    r.require(dates == ["2095-07-02", "2090-01-01", "2100-12-31"], f"Wrong dates: {dates}")


def wet_masks(root):
    """Count only the trusted oxygen domain, including its existing leading top fill."""
    with nc.Dataset(root/"o2.nc") as base, ExitStack() as stack:
        first = np.full(base["o2"].shape[-2:], -1, dtype="i2")
        for k in range(len(base["depth"])):
            first[(first == -1) & np.isfinite(values(base["o2"], (0, k)))] = k
        for res, step in (("0p05", 1), ("0p25", 5)):
            ds = stack.enter_context(nc.Dataset(root/"products"/f"wet-{res}.nc", "w"))
            for axis, stride in (("depth", 1), ("lat", step), ("lon", step)):
                coord = base[axis][::stride]
                ds.createDimension(axis, len(coord))
                out = ds.createVariable(axis, coord.dtype, (axis,))
                out.units = base[axis].units
                out[:] = coord
            wet = ds.createVariable("wet", "i1", ("depth", "lat", "lon"), zlib=True, complevel=1)
            wet.long_name = "Hindcast oxygen domain including leading top fill at coincident centres"
            for k in range(len(base["depth"])):
                wet[k] = (np.isfinite(values(base["o2"], (0, k))) | (first > k))[::step, ::step]
    return first


def check_member(root, model, first):
    work = root/model
    counts = {key.strip(): int(value) for line in (work/"add.log").read_text().splitlines()
              if line.startswith(("OXYGEN NO DONOR", "ANOMALY FALLBACK ZERO", "TOP ANOMALY FILLED"))
              for key, value in [line.split(":", 1)]}
    r.require(counts["ANOMALY FALLBACK ZERO"] == 0, "Unexpected zero-change substitution")
    delta, = (work/"delta").glob("*.nc")
    with nc.Dataset(work/"historical.nc") as hist, nc.Dataset(work/"future.nc") as future, nc.Dataset(delta) as pair:
        h, f = (values(d["o2"], 0) for d in (hist, future))
        counts["unpaired"] = int((np.isfinite(h) != np.isfinite(f)).sum())
        np.testing.assert_allclose(values(pair["o2"], 0), f-h, atol=1e-8, rtol=1e-6)
        np.testing.assert_array_equal(values(pair["o2_model_historical"], 0), np.where(np.isfinite(f), h, np.nan))
    filled, = (work/"filled").glob("*.nc")
    unsupported = 0
    with (nc.Dataset(root/"o2.nc") as base, nc.Dataset(filled) as src,
          nc.Dataset(member_file(root, model, "0p05")) as fine,
          nc.Dataset(member_file(root, model, "0p25")) as coarse):
        check_product(fine, "o2", base, 1, True)
        check_product(coarse, "o2", base, 5, True)
        # Descend from the deepest layer, remembering only the first wet donor per column.
        anchor = np.full(first.shape, np.nan)
        anchor_flag = anchor.copy()
        for k in reversed(range(len(base["depth"]))):
            ix = (0, k)
            b = values(base["o2"], ix)
            h = values(src["o2_model_historical_filled"], ix)*1000
            d = values(src["o2_filled"], ix)*1000
            no_source = src["o2_change_source"][ix] == -1
            unsupported += int(no_source.sum())
            np.testing.assert_array_equal(np.isnan(d), np.isnan(h))
            np.testing.assert_array_equal(np.isnan(d[np.isfinite(b)]), no_source[np.isfinite(b)])
            ratio = np.divide(b, h, out=np.ones_like(b), where=h > 0)
            expected = b + np.where(d < 0, d*np.minimum(1, ratio), d)
            flags = np.where(np.isfinite(expected), (d < 0) & (ratio < 1), np.nan)
            donor = first == k
            anchor[donor], anchor_flag[donor] = expected[donor], flags[donor]
            expected[first > k], flags[first > k] = anchor[first > k], anchor_flag[first > k]
            for ds, step in ((fine, 1), (coarse, 5)):
                a, flag = values(ds["o2"], ix), values(ds[FLAG], ix)
                valid = np.isfinite(a)
                np.testing.assert_array_equal(valid, np.isfinite(expected[::step, ::step]))
                np.testing.assert_array_equal(valid, np.isfinite(flag))
                r.require(not (a < 0).any() and np.isin(flag[valid], [0, 1]).all(), ds.filepath())
                if step == 1:
                    np.testing.assert_allclose(a, expected, atol=2e-5, rtol=1e-6)
                    np.testing.assert_array_equal(flag, flags)
    r.require(unsupported == counts["OXYGEN NO DONOR"], "Missing-change trace mismatch")
    return counts


def build_and_check(root, res):
    out = root/"products"
    worker(TOOLS/"build_ocean_downscaling_ensemble_products.sh", root/f"ens_{res}.log",
           PRODUCT_ROOT=out, SCENARIO=SCENARIO, WINDOW=WINDOW, RESOLUTION=res,
           MODELS=" ".join(MODELS), MIN_MODELS=5, VALIDATE_INPUT_TIME="fail")
    rows = []
    with ExitStack() as stack:
        def read(path):
            return stack.enter_context(nc.Dataset(path))
        base = read(root/"o2.nc")
        mask = read(out/f"wet-{res}.nc")["wet"]
        inputs = [read(member_file(root, model, res))["o2"] for model in MODELS]
        fields = []
        for name in ("count", "mean", "sd"):
            folder = out/"future/ensemble"/("model_"+name)/SCENARIO/"o2"/WINDOW/res
            path, = folder.glob("*.nc")
            ds = read(path)
            key = "model_count" if name == "count" else "o2"
            check_product(ds, key, base, 1 if res == "0p05" else 5)
            fields.append(ds[key])
        for k, depth in enumerate(base["depth"][:]):
            wet = mask[k].astype(bool)
            a = np.stack([values(v, (0, k)) for v in inputs])
            n, mean, sd = stats(a)
            r.require(not n[~wet].any(), "Contributions outside wet domain")
            for v, expected in zip(fields, (n, mean, sd)):
                np.testing.assert_allclose(values(v, (0, k)), expected, atol=2e-5, rtol=1e-6)
            row = dict(resolution=res, depth_m=float(depth), wet=int(wet.sum()),
                       excluded=int((5-n[wet]).sum()))
            row.update({f"n{i}": int(((n == i) & wet).sum()) for i in range(6)})
            row.update({m: int(np.isfinite(v).sum()) for m, v in zip(MODELS, a)})
            rows.append(row)
    write_csv(root/f"coverage-{res}.csv", rows)
    return {key: sum(row[key] for row in rows) for key in ("wet", "excluded", "n0", "n1")}


def compute(root, report):
    # All products and intermediates stay local during computation.
    (root/"products").mkdir()
    first = wet_masks(root)
    report["scratch_bytes_after_downscaling"] = {}
    for model in MODELS:
        start = time.monotonic()
        print("Starting", model, flush=True)
        downscale(root, model, root/"0p05.txt", root/"0p25.txt", "remapdis")
        report["scratch_bytes_after_downscaling"][model] = sum(
            p.stat().st_size for p in root.rglob("*") if p.is_file())
        counts = check_member(root, model, first)
        counts["seconds"] = time.monotonic()-start
        report["models"][model] = counts
        print(model, counts, flush=True)
        # Release this model's large scratch fields before starting the next.
        for folder in ("add_tmp", "filled", "quarter", "delta"):
            path = root/model/folder
            if path.is_dir():
                shutil.rmtree(path)
    for res in GRIDS:
        report["coverage"][res] = build_and_check(root, res)
        print(res, report["coverage"][res], flush=True)


def publish(products, dest):
    paths = sorted(products.rglob("*.nc"))
    r.require(len(paths) == 18, "Need 10 members, 6 statistics and 2 wet masks")
    size = sum(p.stat().st_size for p in paths)
    r.require(shutil.disk_usage(dest).free > size+10*GIB, "Insufficient room for verified results")
    checksums = {}
    for path in paths:
        relative = path.relative_to(products)
        copied = dest/relative
        copied.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, copied)
        digest = sha(path)
        r.require(sha(copied) == digest, f"Output verification failed: {path}")
        checksums[str(relative)] = digest
    (dest/"checksums.json").write_text(json.dumps(checksums, indent=2))
    return size


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true", help="Requires a dedicated Slurm allocation")
    args = parser.parse_args()
    job = os.environ["SLURM_JOB_ID"] if args.execute else None
    check_ready(job)
    manifest = inventory()
    if not args.execute:
        print(json.dumps(manifest, indent=2))
        return
    r.require(manifest == json.loads((ROOT/"preflight.json").read_text()), "Changed inputs or harness")
    os.umask(0o077)
    home = ROOT/f"trial-{job}"
    home.mkdir(mode=0o700)
    start = time.monotonic()
    report = dict(job=job, host=NODE, models={}, coverage={}, **manifest)
    with tempfile.TemporaryDirectory(prefix=f"o2-global-{job}-", dir=SCRATCH) as tmp:
        root = Path(tmp)
        os.environ["TMPDIR"] = tmp
        print("Private diagnostics", home, "scratch", root, flush=True)
        try:
            report["scratch_free_at_start"] = shutil.disk_usage(root).free
            stage(root, manifest)
            report["staging_seconds"] = time.monotonic()-start
            compute(root, report)
            r.require(inventory() == manifest, "Source metadata changed during execution")
            dest = Path(tempfile.mkdtemp(prefix=f"oxygen-global-{job}-", dir=DEST))
            r.require(dest.stat().st_mode & 0o077 == 0, "Result directory must be private")
            report["results"] = str(dest)
            print("Copying verified trial products to", dest, flush=True)
            report["bytes"] = publish(root/"products", dest)
        finally:
            report["elapsed_seconds"] = time.monotonic()-start
            report["max_rss_kib"] = {k: resource.getrusage(who).ru_maxrss for k, who in
                                     (("driver", resource.RUSAGE_SELF), ("child", resource.RUSAGE_CHILDREN))}
            (home/"report.json").write_text(json.dumps(report, indent=2))
            for path in root.rglob("*"):
                if path.is_file() and path.suffix in (".log", ".csv"):
                    target = home/path.relative_to(root)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, target)
    shutil.copytree(home, dest/"diagnostics")
    for location in (dest, home):
        (location/"COMPLETE").write_text(job+"\n")
    print("Verified private results", dest, flush=True)


if __name__ == "__main__":
    main()
