"""Local restart, HDF recovery and paired donor tests. No scheduler access."""
from collections import deque
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

import netCDF4 as nc
import numpy as np

import phase5 as p
import phase5_checkpoint as cp
from test_phase5 import fixture


def fill_functions(text):
    ns = dict(np=np, deque=deque, _fill_geometry_cache={})
    start = text.index("def build_fill_geometry(")
    exec(text[start:text.index('\noxygen = "', start)], ns)
    return ns


class PairedDonors(unittest.TestCase):
    def test_exact_donors(self):
        repo = p.HERE.parents[2]
        old = fill_functions(subprocess.check_output(
            ["git", "show", f"{p.REVISIONS['reference']}:scripts/core/{p.ADD}"], cwd=repo, text=True))
        new = fill_functions((repo/"scripts/core"/p.ADD).read_text())
        rng = np.random.default_rng(1366634)
        for i in range(28):
            wet = rng.random((17, 21)) > .2
            history = rng.random(wet.shape)
            change = rng.normal(size=wet.shape)
            change[0] = 0
            absent = rng.random(wet.shape) < i/27
            if i == 26:
                absent[:] = True
                absent[0, 0], wet[0, 0] = False, True
                change[0, 0] = 0
            history[absent] = change[absent] = np.nan
            args = (wet, old["build_fill_geometry"](1 + i % 12, 2.), 4)
            scalar = old["fill_slice_distance_weighted"]
            d, count = scalar(change, *args)
            h, _ = scalar(history, *args)
            paired, n = new["fill_slice_distance_weighted"](change, *args, history)
            self.assertEqual(n, count)
            self.assertEqual(d.tobytes(), paired.tobytes())
            self.assertEqual(h.tobytes(), history.tobytes())
            complete = old["fill_slice_require_complete"]
            d, *counts = complete(d, wet)
            h = complete(h, wet)[0]
            paired, *actual = new["fill_slice_require_complete"](paired, wet, history)
            self.assertEqual(counts, actual)
            self.assertEqual(d.tobytes(), paired.tobytes())
            self.assertEqual(h.tobytes(), history.tobytes())
        history[0, 0] = 1.
        with self.assertRaisesRegex(ValueError, "share coastal donors"):
            new["fill_slice_distance_weighted"](change, *args, history)
        with self.assertRaisesRegex(ValueError, "share coastal donors"):
            new["fill_slice_require_complete"](change, wet, history)


class Restart(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.scripts = self.root/"scripts"
        with redirect_stdout(io.StringIO()):
            p.package(self.scripts)
        self.state = cp.private_dir(self.root/"state")
        self.scratch = cp.private_dir(self.root/"scratch")
        self.inputs = fixture(self.root/"inputs", p.JULY)
        self.saved = dict(inputs={str(f): [p.identity(f)] for f in self.inputs.values()},
                          input_sha256={str(f): p.sha(f) for f in self.inputs.values()},
                          files=p.fingerprints(self.scripts))
        self.shapes = {k: (1, 3, n, n) for k, n in dict(native=3, quarter=3, fine=11, coarse=3).items()}

    def run_case(self, job):
        log = cp.private_dir(self.root/("logs-"+job))
        with mock.patch.object(p, "HERE", self.scripts), mock.patch.object(p, "inputs", return_value=self.inputs):
            return p.run_case(0, p.JULY, self.scratch, self.state, log, job, self.saved, self.shapes)

    def test_restart_after_candidate_remap(self):
        original = cp.restore

        def interrupt(stages, *args):
            if stages.root.name == "candidate":
                raise InterruptedError("stop after CDO")
            return original(stages, *args)

        with mock.patch.object(cp, "restore", interrupt), self.assertRaises(InterruptedError):
            self.run_case("100")
        private, = self.scratch.iterdir()
        self.assertFalse((self.state/"case-0/passed.json").exists())
        self.assertFalse((private/"candidate/coarse").exists())
        for name in p.REVISIONS:
            with nc.Dataset(p.one(private/name/"fine")) as ds:
                if name == "candidate":
                    for key in ("o2", p.FLAG):
                        self.assertEqual(ds[key].chunking(), [1, 1, 11, 11])
                        self.assertTrue(ds[key].filters()["zlib"])
        with mock.patch.object(p, "worker", side_effect=AssertionError("unnecessary worker")):
            row = self.run_case("101")
        self.assertEqual(row["runs"]["candidate"]["reused"], ["delta", "addition", "remap"])
        self.assertEqual(len(row["runs"]["reference"]["reused"]), 4)
        self.assertEqual(len(row["verified"]), 4)
        self.assertIsNone(row["percent_saved"])
        self.assertFalse(private.exists())
        with mock.patch.object(p, "pair", side_effect=AssertionError("repeated case")):
            self.assertEqual(self.run_case("102")["original_job"], "101")
            self.saved["files"]["phase5.py"] = "another package"
            with self.assertRaisesRegex(ValueError, "Stale case"):
                self.run_case("103")

    def test_refuse_damaged_checkpoint(self):
        with mock.patch.object(cp, "restore", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            self.run_case("200")
        private, = self.scratch.iterdir()
        raw = p.one(private/"reference"/"raw")
        old = raw.stat()
        with raw.open("r+b") as f:
            f.seek(-1, os.SEEK_END)
            val = f.read(1)[0]
            f.seek(-1, os.SEEK_END)
            f.write(bytes([val ^ 1]))
        os.utime(raw, ns=(old.st_atime_ns, old.st_mtime_ns))
        with mock.patch.object(p, "worker", side_effect=AssertionError), self.assertRaisesRegex(
                ValueError, "Damaged checkpoint"):
            self.run_case("201")
        self.assertFalse((self.state/"case-0/passed.json").exists())
        checkpoint = private/"reference"/"delta.json"
        checkpoint.write_bytes(checkpoint.read_bytes().replace(b'"context": "', b'"context": "bad'))
        with self.assertRaisesRegex(ValueError, "Damaged checkpoint"):
            self.run_case("202")

    def test_workspace_protection(self):
        with cp.exclusive(self.state):
            with self.assertRaises(BlockingIOError), cp.exclusive(self.state):
                self.fail("simultaneous write")
        work = cp.workspace(self.state, self.scratch, "1", "same")
        self.assertEqual(work, cp.workspace(self.state, self.scratch, "2", "same"))
        with self.assertRaisesRegex(ValueError, "mismatch"):
            cp.workspace(self.state, self.scratch, "3", "different")
        work.rename(self.scratch/"held")
        work.mkdir(mode=0o700)
        with self.assertRaisesRegex(ValueError, "changed"):
            cp.workspace(self.state, self.scratch, "4", "same")

    def test_same_size_input_mutation(self):
        f = self.inputs["fine"]
        old = f.stat()
        f.write_bytes(f.read_bytes().replace(b"xfirst = 0", b"xfirst = 1"))
        os.utime(f, ns=(old.st_atime_ns, old.st_mtime_ns))
        with mock.patch.object(p, "worker", side_effect=AssertionError), self.assertRaisesRegex(
                ValueError, "checksum"):
            self.run_case("300")


# Fail only the fine input read on the second layer, after a partial restore.
INJECT = """
import os
import oxygen_transfer as transfer
old_values = transfer.values
def simulate(field, key):
    if field.shape[-1] == 11 and field.name == 'o2' and key == (0, 1):
        marker = os.path.join(os.environ["TMPDIR"], "fault")
        if not os.path.exists(marker):
            open(marker, "w").close()
            raise RuntimeError("NetCDF: HDF error")
    return old_values(field, key)
transfer.values = simulate
"""


class Recovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name).resolve()
        package = cls.root/"scripts"
        with redirect_stdout(io.StringIO()):
            p.package(package)
        cls.scripts = package/"candidate"
        cls.paths = fixture(cls.root/"inputs", p.JULY)
        cls.shapes = {k: (1, 3, n, n) for k, n in dict(native=3, quarter=3, fine=11, coarse=3).items()}
        cls.run_root = cls.root/"control"
        p.run_variant(cls.run_root, cls.root/"logs", cls.scripts, p.JULY, cls.paths, cls.shapes)
        cls.program = cp.restore_program(cls.scripts/p.ADD, cls.scripts/p.DELTA)

    def setUp(self):
        self.base = cp.private_dir(self.root/self._testMethodName)
        self.work = cp.private_dir(self.base/"tmp")
        self.log = self.base/"restore.log"
        def validate(path, stage):
            cp.validate_layers(path, stage, p.DIMS, self.shapes.get(stage, self.shapes["coarse"]),
                               lambda ds: p.verify_time(ds, p.JULY[2], "07", True))
        self.stages = cp.Stages(self.base, "case", validate, lambda: None)
        for name in ("fine", "quarter", "raw"):
            path = p.one(self.run_root/name)
            self.stages.files[name] = path, cp.fingerprint(path)

    def replay(self, hook):
        return cp.restore(self.stages, self.work, self.log, self.scripts,
                          hook+self.program, "monthly", self.paths)

    def test_against_unsplit_reference(self):
        def template(path):
            return path.with_name(path.name.replace("_month_07_", "_month_{month}_"))

        window = p.JULY[2]
        start, end, _ = p.dates(window, "07")
        env = dict(VAR="o2", CLIMATOLOGY_MODE="monthly", PHASE5_TOKEN="07",
                   OUT_PREFIX="phase5_o2", BASELINE_TAG=p.HIST, FUTURE_TAG=window,
                   ADD_SCRATCH_ROOT=self.base/"scratch", BASELINE_FILE=template(self.paths["base"]),
                   ANOMALY_FILE=template(p.one(self.run_root/"quarter")), OUT_DIR=self.base/"fine",
                   OUTPUT_TIME_START=str(start.date()), OUTPUT_TIME_END=str(end.date()),
                   NATIVE_SUFFIX="grid_0p05", COASTAL_FILL="yes", COASTAL_FILL_METHOD="distance_weighted",
                   COASTAL_MASK_FILE=template(self.paths["mask"]), COASTAL_MASK_VAR="thetao",
                   FILL_TOP_MISSING="yes", FILL_TOP_MISSING_ANOMALY="yes", COASTAL_FILL_REQUIRE_COMPLETE="yes",
                   REMAP_ANOMALY_TO_BASELINE="yes", ANOMALY_GRIDFILE=self.paths["fine"],
                   ANOMALY_REGRID_METHOD="remapbil", REGRID_OUTPUT="yes", REGRID_GRIDFILE=self.paths["coarse"],
                   REGRID_METHOD="remapdis", REGRID_OUT_DIR=self.base/"coarse", REGRID_SUFFIX="grid_0p25")
        p.worker(self.scripts.parent/"reference"/p.ADD, env, self.base, self.log)
        for stage in ("fine", "coarse"):
            p.compare(p.one(self.base/stage), p.one(self.run_root/stage), stage, p.JULY, self.shapes[stage])

    def test_interrupted_process_leaves_checkpoints_reusable(self):
        with self.assertRaises(InterruptedError):
            self.replay("import os, signal\nos.kill(os.getpid(), signal.SIGTERM)\n")
        self.stages.verify()
        self.work = cp.private_dir(self.base/"next")
        self.log = self.base/"next.log"
        self.assertFalse(self.replay("")["recovered"])
        p.compare(p.one(self.run_root/"coarse"), p.one(self.work/"coarse"), "coarse",
                  p.JULY, self.shapes["coarse"])

    def test_one_recovery_only(self):
        result = self.replay(INJECT)
        self.assertTrue(result["recovered"])
        self.assertEqual(self.log.read_text().count("Restore attempt"), 2)
        p.compare(p.one(self.run_root/"coarse"), p.one(self.work/"coarse"), "coarse",
                  p.JULY, self.shapes["coarse"])
        self.stages.verify()

    def test_permanent_error(self):
        with self.assertRaisesRegex(ValueError, "Restore failed"):
            self.replay(INJECT.replace("if not os.path.exists(marker):", "if True:"))
        self.assertEqual(self.log.read_text().count("Restore attempt"), 2)
        with self.assertRaisesRegex(ValueError, "blocked"):
            self.replay("")
        self.stages.verify()

    def test_close_or_validation_error(self):
        # An unrelated HDF error or a scientific rejection must not trigger replay.
        for i, msg in enumerate(("RuntimeError('NetCDF: HDF error')", "ValueError('Bad flag')")):
            self.stages.root = cp.private_dir(self.base/str(i))
            self.log = self.stages.root/"restore.log"
            self.work = cp.private_dir(self.stages.root/"tmp")
            with self.assertRaisesRegex(ValueError, "Restore failed"):
                self.replay("raise "+msg+"\n")
            self.assertEqual(self.log.read_text().count("Restore attempt"), 1)

    def test_no_retry_if_input_changes(self):
        with mock.patch.object(self.stages, "check_inputs", side_effect=ValueError("Input changed")):
            with self.assertRaisesRegex(ValueError, "Input changed"):
                self.replay(INJECT)
        self.assertEqual(self.log.read_text().count("Restore attempt"), 1)


if __name__ == "__main__":
    unittest.main()
