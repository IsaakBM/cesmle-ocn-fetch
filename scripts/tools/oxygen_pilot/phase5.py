"""Phase 5. Package two corrected revisions offline, or inspect a private GRIT package."""
import argparse
import calendar
from contextlib import contextmanager
import datetime as dt
import inspect
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

import netCDF4 as nc
import numpy as np

import phase5_checkpoint as cp

HERE = Path(__file__).resolve().parent
SB5 = Path("/home/SB5")
NODE = "hpc-01.grit.ucsb.edu"
EXCLUDED = ("hpc-11.grit.ucsb.edu", "hpc-17.grit.ucsb.edu")
SCRATCH = Path("/home/hpc-scratch")
JOB = "o2-phase5"
GIB = 1024**3
REVISIONS = {"reference": "e2641ae24cf44812210eb719ea8d71608de9773a",
             "candidate": "worktree (see files)"}
DELTA = "delta_from_climatologies.slurm.sh"
ADD = "add_anomaly_to_baseline_with_coastal_fill.slurm.sh"
LAUNCHER = "phase5.slurm.sh"
HIST = "2006-2014"
JULY = ("IPSL-CM6A-LR", "ssp245", "2050-2060", "07")
CASES = (JULY,
         ("UKESM1-0-LL", "ssp585", "2090-2100", "DJF"),
         ("CNRM-ESM2-1", "ssp126", "2050-2060", "02"),
         ("MPI-ESM1-2-HR", "ssp245", "2030-2040", "DJF"),
         ("MPI-ESM1-2-LR", "ssp585", "2090-2100", ""),
         JULY)
DIMS = ("time", "depth", "lat", "lon")
FLAG = "o2_fractional_applied"
HISTORY = "o2_model_historical"
DIAGNOSTICS = ("OXYGEN NO DONOR", "OXYGEN FRACTIONAL", "ANOMALY FALLBACK ZERO",
               "TOP ANOMALY FILLED", "TOP LEVELS FILLED", "ANOMALY CELLS FILLED",
               "ANOMALY FORCE FILLED", "FORCE FILL MAX WAVE", "FIRST VALID INDEX")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(p):
    return cp.fingerprint(p)[1]


def command(*args):
    return subprocess.check_output(args, text=True, timeout=40).strip()


def source_stat(path):
    """Only retry transient SB5 metadata errors. Never reuse a cached stat."""
    import errno
    import os
    import sys
    import time

    delays = (1, 2, 4, 8)
    transient = (errno.ENOENT, errno.ESTALE, errno.EIO, errno.ETIMEDOUT)
    for attempt in range(len(delays) + 1):
        try:
            info = path.stat()
        except OSError as error:
            if path.parts[:3] != ("/", "home", "SB5") or error.errno not in transient:
                raise
            delay = delays[attempt] if attempt < len(delays) else None
            print(f"[SOURCE STAT] {time.time():.3f} {os.uname().nodename} {path} "
                  f"attempt={attempt+1} errno={error.errno} retry_seconds={delay}",
                  file=sys.stderr, flush=True)
            if delay is None:
                raise
            time.sleep(delay)
        else:
            if attempt:
                print(f"[SOURCE STAT] {path} recovered on attempt={attempt+1} "
                      f"inode={info.st_ino} size={info.st_size} mtime_ns={info.st_mtime_ns}",
                      file=sys.stderr, flush=True)
            return info


def source_signatures(paths):
    return [(s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns) for s in (source_stat(p) for p in paths)]


def guard_batch(body, variant):
    """Install the same source checks in both pinned, private batch loops."""
    marker = b"env = os.environ.copy()\n"
    helpers = (inspect.getsource(source_stat) + "\n" + inspect.getsource(source_signatures)).encode()
    edits = [(marker, b"import stat\n" + helpers + b"\n" + marker, 1),
             (b"if not path.is_file():", b"if not stat.S_ISREG(source_stat(path).st_mode):", 1)]
    if variant == "reference":
        edits.extend([
            (b"[(p.stat().st_size, p.stat().st_mtime_ns) for p in paths]", b"source_signatures(paths)", 3),
            (b"sum(p.stat().st_size for p in paths)", b"sum(source_stat(p).st_size for p in paths)", 1)])
    else:
        edits.append((b"[(st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns) for st in (p.stat() for p in paths)]",
                      b"source_signatures(paths)", 1))
    for old, new, count in edits:
        require(body.count(old) == count, f"Review {variant} batch guard: {old!r}")
        body = body.replace(old, new)
    return body


def package(out):
    """Freeze an immutable reference and a content-addressed worktree candidate."""
    directives = (HERE/LAUNCHER).read_text().splitlines()
    require(NODE not in EXCLUDED and f"#SBATCH --nodelist={NODE}" in directives
            and "#SBATCH --exclude=" + ",".join(EXCLUDED) in directives, "Review Phase 5 node selection")
    repo = HERE.parents[2]
    out.mkdir(mode=0o700)
    for name in ("phase5.py", "phase5_checkpoint.py", LAUNCHER):
        shutil.copyfile(HERE/name, out/name)
    for variant, revision in REVISIONS.items():
        dest = out/variant
        dest.mkdir()
        for name in (ADD, DELTA, "oxygen_transfer.py"):
            if variant == "candidate":
                body = (repo/"scripts"/"core"/name).read_bytes()
            else:
                body = subprocess.check_output(["git", "show", f"{revision}:scripts/core/{name}"], cwd=repo)
            if name == "oxygen_transfer.py":
                body = cp.guard_native_read(body)
            if name == DELTA:
                # Both workers source this loop. Restrict the private copies
                # identically so a case cannot fan out to 12 months or 4 seasons.
                marker = b"for token in tokens:\n"
                require(body.count(marker) == 1, "Review batch selector")
                body = body.replace(marker, marker + b"    if token != env['PHASE5_TOKEN']: continue\n")
                body = guard_batch(body, variant)
            (dest/name).write_bytes(body)
            if name.endswith(".sh"):
                command("bash", "-n", str(dest/name))
        compile(cp.restore_program(dest/ADD, dest/DELTA), "restore", "exec")
    command("bash", "-n", str(out/LAUNCHER))
    print(json.dumps(fingerprints(out), indent=2, sort_keys=True))


def fingerprints(root):
    files = [root/"phase5.py", root/"phase5_checkpoint.py", root/LAUNCHER]
    files += [root/v/n for v in REVISIONS for n in (ADD, DELTA, "oxygen_transfer.py")]
    return {str(p.relative_to(root)): sha(p) for p in files}


def mode(token):
    return "whole" if not token else "monthly" if token.isdigit() else "seasonal"


def tag(token):
    return ("month_" if token.isdigit() else "season_") + token + "_" if token else ""


def dates(window, token):
    first, last = map(int, window.split("-"))
    start, end = (int(token), int(token)) if token.isdigit() else {
        "DJF": (12, 2), "MAM": (3, 5), "JJA": (6, 8), "SON": (9, 11), "": (1, 12)}[token]
    a = dt.datetime(first - (token == "DJF"), start, 1)
    b = dt.datetime(last, end, calendar.monthrange(last, end)[1])
    return a, b, a + dt.timedelta(days=(b - a).days // 2)


def verify_time(ds, window, token, strict):
    t = ds["time"]
    name = t.climatology
    bounds = ds[name]
    start, end, mid = dates(window, token)
    require(t.shape == (1,) and bounds.shape == (1, 2), ds.filepath())
    if strict:
        require(name == "time_bnds" and t.units == bounds.units and
                t.calendar == bounds.calendar == "proleptic_gregorian" and "bounds" not in t.ncattrs(),
                f"Noncanonical time in {ds.filepath()}")
        require(not any(k.startswith(("climatology_bnds", "time_bnds_")) or k == "time_bounds"
                        for k in ds.variables), f"Detached bounds in {ds.filepath()}")
    for var, expected in ((t, [mid]), (bounds, [start, end])):
        raw = var[:].ravel()
        require(not np.ma.is_masked(raw), "Missing date")
        np.testing.assert_allclose(raw, nc.date2num(expected, var.units, var.calendar), atol=1e-8, rtol=0)
    require(ds.climatology_window_start == str(start.date()) and
            ds.climatology_window_end == str(end.date()), f"Wrong dates in {ds.filepath()}")
    if token:
        years = int(window[-4:]) - int(window[:4]) + 1
        require(ds.climatology_product_type == mode(token), "Wrong period type")
        if token.isdigit():
            require(int(ds.climatology_month) == int(token) and not hasattr(ds, "climatology_season"),
                    "Wrong month")
        else:
            require(ds.climatology_season == token and int(ds.climatology_season_years) == years
                    and ds.climatology_weighting and not hasattr(ds, "climatology_month"), "Wrong season")
        require(int(ds.climatology_selected_timesteps) == years * (1 if token.isdigit() else 3),
                "Wrong sample count")


def inputs(case, sb5=SB5):
    model, scenario, window, token = case
    member = "r1i1p1f2" if model in ("CNRM-ESM2-1", "UKESM1-0-LL") else "r1i1p1f1"
    stage = "clim_" + (mode(token) if token else "windows")
    reanalysis = sb5/"reanalysis"
    bio = reanalysis/"global_ocean_biogeochemistry_hindcast"
    glorys = reanalysis/"glorys12v1/monthly_0p05"
    result = {
        "fine": glorys/"grid_0p05_global.txt",
        "coarse": bio/"monthly_0p25/grid_0p25_global.txt",
        "base": bio/"monthly_0p05_glorys_coast/o2"/stage/
                f"global_ocean_biogeochemistry_hindcast_o2_clim_{tag(token)}{HIST}_grid_0p05_global.nc",
        "mask": glorys/"thetao"/stage/f"glorys12v1_thetao_clim_{tag(token)}{HIST}.nc",
    }
    for role, exp, years in (("historical", "historical", HIST), ("future", scenario, window)):
        result[role] = (sb5/"ipcc_esgf/monthly_1deg"/model/member/exp/"o2"/stage/
                        f"ipcc_esgf_{model}_{exp}_{member}_o2_clim_{tag(token)}{years}.nc")
    return result


def identity(path):
    info = source_stat(path)
    return [info.st_ino, info.st_size, info.st_mtime_ns]


def inventory(cases=CASES):
    records = {}
    depths = None
    for case in cases:
        for role, path in inputs(case).items():
            if str(path) in records:
                continue
            stamp = identity(path)
            if role in ("fine", "coarse"):
                rate = 20 if role == "fine" else 4
                grid = dict(line.replace(" ", "").split("=", 1)
                            for line in path.read_text().splitlines() if "=" in line)
                spec = dict(xfirst=-180, yfirst=-90, xinc=1/rate, yinc=1/rate,
                            xsize=360*rate, ysize=180*rate+1)
                require(grid["gridtype"] == "lonlat" and all(float(grid[k]) == v for k, v in spec.items()),
                        str(path))
                records[str(path)] = [stamp, sha(path)]
                continue
            with nc.Dataset(path) as ds:
                rate = 20 if role in ("base", "mask") else 1
                field = ds["thetao" if role == "mask" else "o2"]
                require(field.dimensions == DIMS and field.shape == (1, 50, 180*rate+1, 360*rate), str(path))
                if role != "mask":
                    require(field.units == ("mol m-3" if rate == 1 else "mmol m-3"), str(path))
                for axis, extent in (("lat", 90), ("lon", 180)):
                    np.testing.assert_allclose(ds[axis][:], np.arange(len(ds[axis]))/rate-extent,
                                               atol=1e-8, rtol=0)
                z = ds["depth"][:]
                if depths is None:
                    depths = z
                require(ds["depth"].units == "m" and np.all(np.diff(z) > 0), "Invalid depths")
                np.testing.assert_array_equal(depths, z)
                if case[3] or role == "future":
                    verify_time(ds, case[2] if role == "future" else HIST, case[3], False)
                else:
                    # Legacy whole-window inputs use time:bounds and may
                    # end at the first instant of the next calendar year.
                    t, b = ds["time"], ds["time_bnds"]
                    lo, hi = nc.num2date(b[:].ravel(), getattr(b, "units", t.units),
                                         getattr(b, "calendar", t.calendar))
                    mid = nc.num2date(t[0], t.units, t.calendar)
                    require(lo.year == 2006 and mid.year == 2010 and
                            (hi.year == 2014 or hi.strftime("%Y-%m-%d") == "2015-01-01"), str(path))
                records[str(path)] = [stamp, list(field.shape)]
    return dict(revisions=REVISIONS, cases=cases, inputs=records, files=fingerprints(HERE),
                input_sha256={key: sha(Path(key)) for key in records})


def worker(script, env, folder, log):
    # Isolate inherited production settings. The child launches only local workers.
    options = dict(PATH=os.environ["PATH"], HOME=str(folder), TMPDIR=str(folder),
                   PYTHONDONTWRITEBYTECODE="1", OPENBLAS_NUM_THREADS="1",
                   MKL_NUM_THREADS="1", OMP_NUM_THREADS="1")
    options.update({k: str(v) for k, v in env.items()})
    start = time.monotonic()
    with log.open("x") as stream:
        args = script if isinstance(script, list) else ["bash", str(script)]
        proc = subprocess.Popen(args, cwd=folder, env=options,
                                stdout=stream, stderr=subprocess.STDOUT)
        _, status, usage = os.wait4(proc.pid, 0)
        proc.returncode = os.waitstatus_to_exitcode(status)
    require(proc.returncode == 0, f"Worker failed, see {log}")
    return dict(seconds=time.monotonic()-start, cpu_seconds=usage.ru_utime+usage.ru_stime,
                max_rss_kib=usage.ru_maxrss / (1024 if sys.platform == "darwin" else 1))


def one(folder):
    path, = folder.glob("*.nc")
    return path


def run_variant(root, logs, scripts, case, paths, shapes, source_hashes=None, verified=None,
                stage_factory=cp.Stages):
    _, _, window, token = case
    cp.private_dir(root)
    cp.private_dir(logs)
    placeholder = "{month}" if token.isdigit() else "{season}"

    def template(p):
        if not token:
            return p
        require(tag(token) in p.name, str(p))
        return p.with_name(p.name.replace(tag(token), tag(token).replace(token, placeholder)))

    def validate(path, stage):
        def check_dates(ds):
            verify_time(ds, window, token, scripts.name == "candidate")
        shape = shapes["coarse" if stage == "raw" else stage]
        cp.validate_layers(path, stage, DIMS, shape, check_dates)

    inputs_at_start = {str(p): cp.fingerprint(p) for p in paths.values()}
    if source_hashes is not None:
        require(all(source_hashes[key] == value[1] for key, value in inputs_at_start.items()),
                "Input checksum differs from preflight")
    context = dict(case=case, variant=scripts.name, inputs=inputs_at_start, shapes=shapes,
                   package=fingerprints(scripts.parent))

    def unchanged():
        for path in paths.values():
            require(cp.signature(path) == inputs_at_start[str(path)][0], f"Input changed: {path}")

    stages = stage_factory(root, context, validate, unchanged)
    settings = dict(VAR="o2", CLIMATOLOGY_MODE=mode(token), PHASE5_TOKEN=token,
                    OUT_PREFIX="phase5_o2", BASELINE_TAG=HIST, FUTURE_TAG=window)

    def delta(work):
        env = dict(settings, DELTA_SCRATCH_ROOT=work/"scratch", DELTA_MODE="additive",
                   BASELINE_FILE=template(paths["historical"]), FUTURE_FILE=template(paths["future"]),
                   OUT_DIR=work/"native", REGRID_DELTA="yes", GRIDFILE=paths["coarse"],
                   METHOD="remapdis", REGRID_OUT_DIR=work/"quarter", REGRID_SUFFIX="grid_0p25")
        return worker(scripts/DELTA, env, work, logs/"delta.log")

    def addition(work):
        start, end, _ = dates(window, token)
        env = dict(settings, ADD_SCRATCH_ROOT=work/"scratch", BASELINE_FILE=template(paths["base"]),
                   ANOMALY_FILE=template(one(root/"quarter")), OUT_DIR=work/"fine",
                   OUTPUT_TIME_START=str(start.date()), OUTPUT_TIME_END=str(end.date()),
                   NATIVE_SUFFIX="grid_0p05", COASTAL_FILL="yes", COASTAL_FILL_METHOD="distance_weighted",
                   COASTAL_MASK_FILE=template(paths["mask"]), COASTAL_MASK_VAR="thetao",
                   FILL_TOP_MISSING="yes", FILL_TOP_MISSING_ANOMALY="yes", COASTAL_FILL_REQUIRE_COMPLETE="yes",
                   REMAP_ANOMALY_TO_BASELINE="yes", ANOMALY_GRIDFILE=paths["fine"],
                   ANOMALY_REGRID_METHOD="remapbil", REGRID_OUTPUT="no")
        timing = worker(scripts/ADD, env, work, logs/"addition.log")
        diagnostics = {}
        text = (logs/"addition.log").read_text()
        for k in DIAGNOSTICS:
            value, = re.findall(r"^" + k + r"[ ]*:[ ]*(\d+|None)[ ]*$", text, re.M)
            diagnostics[k] = value
        require(diagnostics["ANOMALY FALLBACK ZERO"] == "0", "Unsourced zero change")
        return dict(timing, diagnostics=diagnostics)

    def remap(work):
        # Same selection, method and period compression as remap_preserving_qc_mask.
        fine = one(root/"fine")
        raw = cp.private_dir(work/"raw")/fine.name.replace("_grid_0p05.nc", "_grid_0p25.nc")
        args = ["cdo", "-L", "-O"]
        if token:
            args += ["-f", "nc4c", "-z", "zip_1"]
        args += ["remapdis,"+str(paths["coarse"]), "-selname,o2,"+FLAG, fine, raw]
        return worker(args, {}, work, logs/"remap.log")

    def restore(work):
        program = cp.restore_program(scripts/ADD, scripts/DELTA)
        return cp.restore(stages, work, logs/"restore.log", scripts, program, mode(token), paths)

    timing = {}
    for name, outputs, action in (("delta", ("native", "quarter"), delta),
                                  ("addition", ("fine",), addition),
                                  ("remap", ("raw",), remap),
                                  ("restore", ("coarse",), restore)):
        timing[name] = stages.step(name, outputs, action)
    unchanged()
    stages.verify()
    if verified is not None:
        verified.update(stages.files)
    return dict(timing=timing, diagnostics=timing["addition"]["diagnostics"],
                reused=stages.reused, recovered=timing["restore"]["recovered"],
                seconds=sum(record["seconds"] for record in timing.values()))


def compare(left, right, stage, case, shape):
    delta = stage in ("native", "quarter")
    companion = HISTORY if delta else FLAG
    fields = ("o2", companion)
    valid = 0
    with nc.Dataset(left) as a, nc.Dataset(right) as b:
        for ds in (a, b):
            verify_time(ds, case[2], case[3], ds is b)
            require(ds["o2"].units == ("mol m-3" if delta else "mmol m-3"), "Wrong oxygen units")
            if delta:
                require(ds[HISTORY].units == "mol m-3", "Wrong paired history units")
            else:
                oxygen = ds["o2"]
                require(oxygen.oxygen_transfer_method == "limited_fractional_decline" and
                        oxygen.oxygen_scale_factor == 1000 and
                        oxygen.oxygen_ensemble_support == "exclude_missing_change", "Incorrect oxygen method")
            for name in fields:
                require(ds[name].dimensions == DIMS and ds[name].shape == shape, f"Bad shape {name}")
        for name in ("depth", "lat", "lon", *fields):
            x, y = a[name], b[name]
            require(x.dimensions == y.dimensions and x.dtype == y.dtype and
                    set(x.ncattrs()) == set(y.ncattrs()), f"Schema differs for {name}")
            for k in x.ncattrs():
                np.testing.assert_equal(x.getncattr(k), y.getncattr(k), err_msg=f"{name}.{k}")
            if name not in fields:
                require(x[:].tobytes() == y[:].tobytes(), f"Different coordinates {name}")
            else:
                x.set_auto_maskandscale(False)
                y.set_auto_maskandscale(False)
        for k in range(shape[1]):
            masks = []
            for name in fields:
                x, y = a[name][0, k], b[name][0, k]
                require(x.tobytes() == y.tobytes(), f"{stage} {name} differs at level {k}")
                good = np.isfinite(x)
                for attr in ("_FillValue", "missing_value"):
                    if attr in a[name].ncattrs():
                        good &= ~np.isin(x, a[name].getncattr(attr))
                masks.append(good)
                if name == FLAG:
                    require(np.all((x[good] == 0) | (x[good] == 1)), "Bad flag")
                elif not delta or name == HISTORY:
                    require(np.all(x[good] >= 0), "Negative concentration")
            require(np.array_equal(*masks), f"Unpaired mask {stage} level {k}")
            valid += int(masks[0].sum())
        require(valid > 0, "Empty product")
    return dict(finite=valid, reference_bytes=left.stat().st_size, candidate_bytes=right.stat().st_size)


def pair(i, case, scratch, logs, paths, scripts, shapes, source_hashes=None):
    order = list(REVISIONS)
    if i % 2:
        order.reverse()
    signatures = {p: identity(p) for p in paths.values()}
    runs = {}
    for name in order:
        print(case, name, flush=True)
        runs[name] = run_variant(scratch/name, logs/name, scripts/name, case, paths, shapes, source_hashes)
        require(all(identity(p) == sig for p, sig in signatures.items()), "Input changed during comparison")
    a, b = runs["reference"], runs["candidate"]
    require(a["diagnostics"] == b["diagnostics"], "Fill diagnostics changed")
    verified = {}
    for stage, shape in shapes.items():
        verified[stage] = compare(one(scratch/"reference"/stage), one(scratch/"candidate"/stage),
                                  stage, case, shape)
    clean = not any(run["reused"] or run["recovered"] for run in runs.values())
    return dict(case=case, order=order, runs=runs, verified=verified, clean_timing=clean,
                percent_saved=100 * (1 - b["seconds"]/a["seconds"]) if clean else None)


def check_queue(queue, job=None):
    seen = False
    for line in queue.splitlines():
        number, name, state, node = line.split("|")
        if number == job:
            require(node not in EXCLUDED and (name, state, node) == (JOB, "RUNNING", NODE), "Unexpected allocation")
            seen = True
        elif name not in ("ssh-cmd", "ssh-pty"):
            raise ValueError(f"Another job is active or pending: {line}")
    require(not job or seen, "Allocation missing from queue")


def scratch_root():
    root = SCRATCH / command("id", "-un")
    require(root.resolve(strict=True) == root and root.is_dir() and root.stat().st_uid == os.getuid()
            and os.access(root, os.W_OK | os.X_OK), f"Unsafe or unwritable scratch path {root}")
    require(command("findmnt", "-n", "-o", "FSTYPE", "-T", str(root)) == "beegfs",
            f"Expected BeeGFS at {root}")
    free = shutil.disk_usage(root).free
    require(free >= 224*GIB, f"Insufficient scratch at {root}: {free} bytes free")
    return root


@contextmanager
def case_workspace(root, job):
    private = Path(tempfile.mkdtemp(prefix=f"oxygen-phase5-{job}-", dir=root))
    stamp = private.lstat()
    try:
        require(stamp.st_uid == os.getuid() and not stamp.st_mode & 0o077, "Unsafe scratch permissions")
        print("Scratch", private, "device", stamp.st_dev, "inode", stamp.st_ino,
              "free bytes", shutil.disk_usage(private).free, flush=True)
        # Exercise the same filesystem operations as staging before starting the clock.
        probe = private/".probe"
        probe.write_text(job)
        moved = probe.rename(private/".ready")
        require(moved.read_text() == job, "Scratch probe failed")
        yield private
    finally:
        # A missing or replaced directory must fail the case. Never clean a replacement.
        require(os.path.samestat(stamp, private.lstat()), f"Scratch directory changed: {private}")
        shutil.rmtree(private)


def ready(job=None):
    require(HERE.parent == Path.home().resolve() and HERE.name.startswith("oxygen-phase5-")
            and HERE.stat().st_uid == os.getuid() and not HERE.stat().st_mode & 0o077,
            "Use an owner-only Phase 5 package under HOME")
    require(__debug__ and all(shutil.which(n) for n in ("cdo", "bash", "rsync")), "Check dependencies")
    check_queue(command("squeue", "-rh", "-u", command("id", "-un"), "-o", "%i|%j|%T|%N"), job)
    if job:
        env = os.environ
        require(job.isdecimal() and Path(env["SLURM_SUBMIT_DIR"]).resolve() == HERE
                and command("hostname", "-f") == NODE and env["SLURM_JOB_PARTITION"] == "grit_nodes"
                and int(env["SLURM_MEM_PER_NODE"]) >= 512*1024
                and int(env["SLURM_CPUS_PER_TASK"]) >= 2, "Wrong allocation")
    return scratch_root()


def execute():
    job = os.environ["SLURM_JOB_ID"]
    ready(job)
    # Keep the automounted input directory busy across long local-only steps.
    mount = os.open(SB5, os.O_RDONLY | os.O_DIRECTORY)
    try:
        print("SB5 mount", command("findmnt", "-n", "-o", "TARGET,FSTYPE,OPTIONS", "-T", str(SB5)),
              flush=True)
        with cp.exclusive(HERE):
            run_cases(job)
    finally:
        os.close(mount)


def run_case(i, case, scratch, state, logs, job, saved, shapes):
    """Resume only in the same owner-only package under an identical preflight."""
    context = cp.digest([saved, i, case, shapes])
    case_state = cp.private_dir(state/f"case-{i}")
    done = case_state/"passed.json"
    paths = inputs(case)
    require(all(identity(p) == saved["inputs"][str(p)][0] for p in paths.values()), "Input changed")
    if done.exists():
        receipt = cp.load(done)
        row = receipt["row"]
        require(receipt["context"] == context and set(row["verified"]) == set(shapes)
                and tuple(row["case"]) == case, "Stale case receipt")
        print("[RESUME] Verified case", i, "from", receipt["job"], flush=True)
    else:
        private = cp.workspace(case_state, scratch, job, context)
        print("Scratch", private, "case", i, flush=True)
        row = pair(i, case, private, logs, paths, HERE, shapes, saved["input_sha256"])
        require(all(sha(p) == saved["input_sha256"][str(p)] for p in paths.values()),
                "Input content changed during comparison")
        require(fingerprints(HERE) == saved["files"], "Package changed during comparison")
        require(cp.workspace(case_state, scratch, job, context) == private, "Workspace changed")
        receipt = dict(context=context, row=row, job=job)
        cp.save(done, receipt)
    # Commit before cleanup. A crash here leaves a verified result for the next allocation.
    pointer = case_state/"workspace.json"
    if pointer.exists():
        path = Path(cp.load(pointer)["path"])
        if os.path.lexists(path):
            checked = cp.workspace(case_state, scratch, job, context)
            require(checked == path, "Refusing to clean a different workspace")
            shutil.rmtree(checked)
        pointer.unlink()
    row["original_job"] = receipt["job"]
    return row


def run_cases(job):
    manifest = HERE/"preflight.json"
    require(sha(manifest) == os.environ["PHASE5_PREFLIGHT_SHA256"], "Unexpected preflight")
    saved = json.loads(manifest.read_text())
    require(json.loads(json.dumps(inventory())) == saved, "Input or package changed since preflight")
    report = HERE/f"run-{job}"
    report.mkdir(mode=0o700)
    shapes = {key: (1, 50, 180*rate+1, 360*rate)
              for key, rate in (("native", 1), ("quarter", 4), ("fine", 20), ("coarse", 4))}
    state = cp.private_dir(HERE/"checkpoints")
    rows = []
    for i, case in enumerate(CASES):
        scratch = ready(job)
        logs = report/f"case-{i}"
        logs.mkdir()
        row = run_case(i, case, scratch, state, logs, job, saved, shapes)
        (logs/"result.json").write_text(json.dumps(row, indent=2))
        rows.append(row)
        print("PASS", i, "percent saved", row["percent_saved"], flush=True)
    require(json.loads(json.dumps(inventory())) == saved, "Final inventory differs from preflight")
    require(sha(manifest) == os.environ["PHASE5_PREFLIGHT_SHA256"], "Preflight changed")
    clean = [row for row in rows if row["clean_timing"]]
    totals = {v: sum(row["runs"][v]["seconds"] for row in clean) for v in REVISIONS}
    summary = dict(job=job, node=NODE, scratch=str(scratch), preflight=sha(manifest), revisions=REVISIONS,
                   timed_cases=len(clean), total_seconds=totals,
                   percent_saved=100*(1-totals["candidate"]/totals["reference"]) if clean else None,
                   comparisons=rows)
    (report/"summary.json").write_text(json.dumps(summary, indent=2))
    (report/"COMPLETE").write_text(job+"\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--package", type=Path, help="Package pinned reference and current worktree candidate")
    action.add_argument("--execute", action="store_true", help="Dedicated Phase 5 batch allocation only")
    args = parser.parse_args()
    if args.package:
        package(args.package)
    elif args.execute:
        execute()
    else:
        ready()
        print(json.dumps(inventory(), sort_keys=True, indent=2))
