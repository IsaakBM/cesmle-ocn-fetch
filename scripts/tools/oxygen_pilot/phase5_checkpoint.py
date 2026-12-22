"""Verified, private checkpoints and bounded final-remap recovery for the oxygen pilot."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import textwrap
import time

import netCDF4 as nc
import numpy as np


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def signature(path):
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode), f"Expected a regular file: {path}")
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def fingerprint(path):
    before = signature(path)
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(4 * 1024**2), b""):
            h.update(block)
    require(signature(path) == before, f"File changed while hashing: {path}")
    return [before, h.hexdigest()]


def save(path, record):
    """Write the receipt last. Incomplete attempts never count as checkpoints."""
    payload = dict(record=record, sha256=digest(record))
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(json.dumps(payload, sort_keys=True, allow_nan=False).encode())
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stream.name, path)


def load(path):
    signature(path)
    data = json.loads(path.read_bytes())
    require(digest(data["record"]) == data["sha256"], f"Damaged checkpoint: {path}")
    return data["record"]


@contextmanager
def exclusive(folder):
    with (folder/"pilot.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def private_dir(path):
    path.mkdir(mode=0o700, exist_ok=True)
    st = path.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077,
            f"Unsafe checkpoint folder: {path}")
    return path


def workspace(state, scratch, job, context):
    """The package holds the pointer so resubmission can change Slurm job IDs."""
    pointer = state/"workspace.json"
    if pointer.exists():
        saved = load(pointer)
        path = Path(saved["path"])
        require(path.parent == scratch and path.name.startswith("oxygen-phase5-")
                and saved["context"] == context, "Checkpoint workspace mismatch")
        st = path.lstat()
        require(stat.S_ISDIR(st.st_mode) and st.st_ino == saved["inode"]
                and (path/".ready").read_text() == saved["token"], "Scratch directory changed")
        return private_dir(path)
    path = Path(tempfile.mkdtemp(prefix=f"oxygen-phase5-{job}-", dir=scratch))
    token = os.urandom(24).hex()
    probe = path/".probe"
    probe.write_text(token)
    require(probe.rename(path/".ready").read_text() == token, "Scratch probe failed")
    save(pointer, dict(path=str(path), context=context, inode=path.stat().st_ino, token=token))
    return path


def validate_layers(path, stage, dims, shape, verify_dates):
    """Independently reopen and decode all paired data, one depth at a time."""
    delta = stage in ("native", "quarter")
    with nc.Dataset(path) as ds:
        if stage != "raw":
            verify_dates(ds)
        fields = (ds["o2"], ds["o2_model_historical" if delta else "o2_fractional_applied"])
        for v in fields:
            require(v.dimensions == dims and v.shape == shape, f"Bad shape: {path} {v.name}")
        require(fields[0].units == ("mol m-3" if delta else "mmol m-3"), f"Wrong units: {path}")
        if delta:
            require(fields[1].units == "mol m-3", "Wrong history units")
        elif stage != "raw":
            require(fields[0].oxygen_transfer_method == "limited_fractional_decline"
                    and fields[0].oxygen_scale_factor == 1000
                    and fields[0].oxygen_ensemble_support == "exclude_missing_change", "Bad method")
        for axis in dims[1:]:
            values = ds[axis][:]
            require(not np.ma.is_masked(values) and np.isfinite(values).all(), f"Bad axis {axis}")
        for k in range(shape[1]):
            x, y = [np.ma.asarray(v[0, k], dtype=float).filled(np.nan) for v in fields]
            require(not np.isinf(x).any() and not np.isinf(y).any()
                    and np.array_equal(np.isnan(x), np.isnan(y)), f"Invalid pair {path} layer {k}")
            if delta:
                require(not (y < 0).any(), "Negative history")
            else:
                require(not (x < 0).any(), "Negative oxygen")
                if stage != "raw":
                    require(np.all(np.isnan(y) | (y == 0) | (y == 1)), "Non-binary flag")


class Stages:
    """Each receipt binds exact outputs to upstream receipts and the variant's inputs."""
    def __init__(self, root, context, validate, check_inputs):
        self.root = root
        self.key = digest(context)
        self.validate = validate
        self.check_inputs = check_inputs
        self.reused = []
        self.files = {}

    def verify(self, names=None):
        for stage in self.files if names is None else names:
            path, expected = self.files[stage]
            require(fingerprint(path) == expected, f"Checkpoint changed: {path}")

    def step(self, name, outputs, produce):
        receipt = self.root/(name+".json")
        self.check_inputs()
        if receipt.exists():
            row = load(receipt)
            require(row["context"] == self.key and set(row["outputs"]) == set(outputs),
                    f"Stale checkpoint: {receipt}")
            for key in outputs:
                path, = (self.root/key).glob("*.nc")
                expected = row["outputs"][key]
                require([path.name, fingerprint(path)] == expected, f"Damaged checkpoint: {path}")
                self.validate(path, key)
            self.reused.append(name)
            print("[RESUME]", receipt, flush=True)
        else:
            with tempfile.TemporaryDirectory(dir=self.root, prefix=".attempt-") as tmp:
                work = Path(tmp)
                metrics = produce(work)
                pending = {}
                for key in outputs:
                    path, = (work/key).glob("*.nc")
                    before = signature(path)
                    self.validate(path, key)
                    require(signature(path) == before, f"Changed during validation: {path}")
                    pending[key] = path
                self.check_inputs()
                self.verify()
                records = {}
                for key, path in pending.items():
                    folder = private_dir(self.root/key)
                    final = folder/path.name
                    require(all(p == final for p in folder.iterdir()), f"Unexpected file in {folder}")
                    os.replace(path, final)
                    records[key] = [final.name, fingerprint(final)]
                row = dict(context=self.key, outputs=records, metrics=metrics)
                save(receipt, row)
                print("[CHECKPOINT]", receipt, flush=True)
        for key, (filename, stamp) in row["outputs"].items():
            self.files[key] = self.root/key/filename, stamp
        self.key = digest(row)
        return row["metrics"]

def restore_program(add_script, batch_script):
    """Reuse each revision's actual time restoration and full publication validator."""
    body = add_script.read_text().split("<<'PY_RESTORE_CLIMATOLOGY_TIME'\n")
    require(len(body) == 2, "Review restore entry point")
    code, _ = body[1].split("\nPY_RESTORE_CLIMATOLOGY_TIME\n")
    require("restore_output(source, destination)" in code, "Missing support restoration")
    validator = batch_script.read_text().split("\ndef validate_period_product(")
    require(len(validator) == 2, "Review period validation")
    validation, _ = validator[1].split("\ntry:\n    for token, paths, signatures, future_dates in pairs:")
    # An error while closing either file supersedes the fine read exception.
    # Only the typed error escaping both context managers may request a replay.
    return """import sys, traceback
import netCDF4 as nc
from oxygen_transfer import NativeReadError
from pathlib import Path
mode, baseline, future, mask = sys.argv[3:]
sys.argv = sys.argv[:3]
print('NetCDF versions', nc.__version__, nc.__netcdf4libversion__, nc.__hdf5libversion__, flush=True)
try:
""" + textwrap.indent(code, "    ") + """
except NativeReadError:
    traceback.print_exc()
    sys.exit(75)
addition = True
period_field = {'monthly': 'month', 'seasonal': 'season'}.get(mode)
env = {'VAR': 'o2', 'ANOMALY_MODE': 'additive'}
def validate_period_product(""" + validation + """
validate_period_product(Path(destination_path), Path(baseline).resolve(), Path(future).resolve(), Path(mask).resolve())
"""


def guard_native_read(body):
    """Instrument the same one read in each private oxygen module."""
    line = b'        valid = np.isfinite(values(source["o2"], key)[centres])'
    require(body.count(line) == 1, "Review fine input read")
    return body.replace(line, b'''        try:
            valid = np.isfinite(values(source["o2"], key)[centres])
        except RuntimeError as exc:
            if str(exc) != "NetCDF: HDF error":
                raise
            raise NativeReadError(f"Fine o2 read {source.filepath()} layer {key}") from exc''') + b'''

class NativeReadError(RuntimeError):
    """Only a fine-grid HDF read failure during oxygen restoration."""
'''


def restore(stages, work, log, scripts, program, mode, inputs):
    """Keep CDO output untouched. A second process always starts from a fresh copy."""
    fine, _ = stages.files["fine"]
    raw, original = stages.files["raw"]
    quarter, _ = stages.files["quarter"]
    output = private_dir(work/"coarse")/raw.name
    retry_marker = stages.root/"restore-retry.json"
    start = time.monotonic()
    if retry_marker.exists():
        require(load(retry_marker) == dict(context=stages.key, status="allowed"),
                "Recovery already consumed or blocked")
        first = 1
    else:
        first = 0
    with log.open("x") as stream:
        for attempt in range(first, 2):
            if attempt:
                save(retry_marker, dict(context=stages.key, status="consumed"))
                stages.check_inputs()
                stages.verify()
                for key in ("fine", "raw"):
                    stages.validate(stages.files[key][0], key)
            shutil.copyfile(raw, output)
            require(fingerprint(output)[1] == original[1], "Bad remap copy")
            print("Restore attempt", attempt + 1, fine, output, flush=True, file=stream)
            proc = subprocess.run([sys.executable, "-B", "-", fine, output, mode,
                                   inputs["base"], quarter, inputs["mask"]],
                                  input=program, text=True, cwd=scripts,
                                  env=dict(PATH=os.environ["PATH"], HOME=str(work), TMPDIR=str(work),
                                           OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1"),
                                  stdout=stream, stderr=subprocess.STDOUT)
            if proc.returncode == 0:
                return dict(seconds=time.monotonic()-start, recovered=bool(attempt))
            if proc.returncode in (-signal.SIGINT, -signal.SIGTERM, -signal.SIGKILL):
                # Stop now. A new allocation may resume an interrupted first attempt.
                # A replay already marked consumed stays consumed.
                raise InterruptedError(f"Restore interrupted by signal {-proc.returncode}, see {log}")
            if proc.returncode != 75 or attempt:
                save(retry_marker, dict(context=stages.key, status="blocked"))
                raise ValueError(f"Restore failed, see {log}")
            save(retry_marker, dict(context=stages.key, status="allowed"))
            output.unlink()
            print("[RETRY] Fresh copy after fine-grid HDF read failure", flush=True)
