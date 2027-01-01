#!/usr/bin/env python3
# ==============================================================================
#  Check the COG runner without accessing a scheduler or scientific datasets
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. These checks do not validate raster contents.
#
#  python3 -IB tests/test_cog_runner.py -v
#  Uses disposable directories, synthetic names and recording commands only.
#  Prints test results and removes its own fixtures on completion.
# ==============================================================================

"""Compare read-only previews with the runner's isolated submission requests."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
RUNNER = Path("scripts/runners/products/run_create_cog_sample_products.sh")
WORKER = Path("scripts/tools/create_cog_sample_products.sh")


# ==============================================================================
#  1. Keep every possible submission and worker invocation inside a private tree
# ==============================================================================

class CogRunner(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "staged tree"
        self.calls = self.root / "calls"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.prefixes = [
            "depths/baseline/thetao",
            "depths/future/ensemble/model_mean/ssp245",
            "layers/future/model/member/ssp585",
        ]
        for prefix in self.prefixes:
            (self.source / prefix).mkdir(parents=True)

        # The child inherits no login environment, site tools or real scheduler.
        for name in ("bash", "dirname", "find", "sort", "tr"):
            (self.bin / name).symlink_to(shutil.which(name, path="/bin:/usr/bin"))
        for name in ("mkdir", "sbatch", "srun", "squeue", "sacct", "scontrol", "scancel"):
            self.recorder(self.bin / name)
        (self.root / RUNNER).parent.mkdir(parents=True)
        shutil.copy(ROOT / RUNNER, self.root / RUNNER)
        helper = Path("scripts/lib/delivery/preview.sh")
        (self.root / helper).parent.mkdir(parents=True)
        shutil.copy(ROOT / helper, self.root / helper)
        (self.root / WORKER).parent.mkdir(parents=True)
        self.recorder(self.root / WORKER)

    def recorder(self, path):
        path.write_text("""#!/bin/bash
printf '%s %s\\n' "${0##*/}" "$*" >> "$CALLS"
case "${0##*/}" in
  sbatch)
    id=8000
    while read -r command args; do
      if [[ "$command" == sbatch ]]; then ((id+=1)); fi
    done < "$CALLS"
    echo "$id"
    ;;
  mkdir) exit 0 ;;
  *) exit 90 ;;
esac
""")
        path.chmod(0o700)

    def snapshot(self):
        return {p: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                for p in self.root.rglob("*") if not p.is_symlink()}

    def invoke(self, **settings):
        env = dict(PATH=str(self.bin), CALLS=str(self.calls), SOURCE_ROOT=str(self.source),
                   COG_ROOT=str(self.root / "output"))
        env.update(settings)
        return subprocess.run(["./" + str(RUNNER)], cwd=self.root, env=env,
                              text=True, capture_output=True, timeout=10)

    def preview(self, error=None, **settings):
        before = self.snapshot()
        result = self.invoke(**settings)
        self.assertFalse(self.calls.exists(), "Unexpected external command")
        self.assertEqual(before, self.snapshot())
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stdout + result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Preview only", result.stdout)
            self.assertNotIn("jobid=", result.stdout)
        return result.stdout


# ==============================================================================
#  2. Exercise the documented first command, explicit modes and invalid inputs
# ==============================================================================

    def historical_preview(self):
        # Retain mixed-catalogue expectations only for the reviewed Git snapshot.
        # test_paper_delivery.py runs both current runners with the actual planner.
        baseline = subprocess.run(
            ["git", "--no-lazy-fetch", "show", f"beea468:{RUNNER}"], cwd=ROOT, capture_output=True,
        )
        if baseline.returncode:
            self.skipTest("Historical preview requires the local beea468 object")
        (self.root / RUNNER).write_bytes(baseline.stdout)

    def test_unbound_preview_is_withheld(self):
        self.preview("PAPER_NODE_TABLE", DRY_RUN="yes")

    def test_historical_default_and_explicit_subtree_plans(self):
        self.historical_preview()
        plan = self.preview()
        self.assertEqual(plan, self.preview(DRY_RUN="yes"))
        self.assertEqual([line for line in plan.splitlines() if line.startswith("Plan conversion")],
                         ["Plan conversion for " + prefix for prefix in self.prefixes])
        self.assertIn("after all conversions succeed", plan)

    def test_historical_other_modes_and_unsplit_selection(self):
        self.historical_preview()
        for mode, phrase in [("single", "with conversion"), ("validate_only", "without conversion")]:
            plan = self.preview(DRY_RUN="yes", SUBMIT_MODE=mode, OVERWRITE="yes")
            self.assertIn(phrase, plan)
        plan = self.preview(DRY_RUN="yes", SPLIT_ENSEMBLE_STATS="no", SPLIT_FUTURE_SCENARIOS="no")
        self.assertIn("Plan conversion for depths/future/ensemble\n", plan)
        self.assertNotIn("ssp245", plan)

    def test_invalid_settings_leave_no_trace(self):
        for name in ("DRY_RUN", "SUBMIT_MODE", "OVERWRITE", "WRITE_MANIFESTS", "VALIDATE",
                     "VALIDATE_RIO", "SPLIT_FUTURE_SCENARIOS", "SPLIT_ENSEMBLE_STATS"):
            with self.subTest(name=name):
                self.preview(name, **{name: "invalid"})
        for name in ("EXPECT_LAYERS_ROWS", "EXPECT_DEPTHS_ROWS", "EXPECT_COMBINED_ROWS"):
            with self.subTest(name=name):
                self.preview("row counts", **{name: "-1"})

    def test_missing_or_empty_inputs(self):
        self.preview("SOURCE_ROOT does not exist", SOURCE_ROOT=str(self.root / "absent"))
        self.historical_preview()
        empty = self.root / "empty"
        empty.mkdir()
        self.preview("No layers/depths subtrees", SOURCE_ROOT=str(empty))
        (empty / "depths/future").mkdir(parents=True)
        self.preview("No layers/depths subtrees", SOURCE_ROOT=str(empty))
        (self.root / WORKER).chmod(0o600)
        self.preview("not executable")


# ==============================================================================
#  3. Confirm the explicit submission path still requests the intended jobs
# ==============================================================================

    def test_explicit_conversion_and_dependent_finalization(self):
        result = self.invoke(DRY_RUN="no", EXCLUDE_NODES="fixture")
        self.assertEqual(result.returncode, 0, result.stderr)
        mkdir, *jobs = self.calls.read_text().splitlines()
        self.assertTrue(mkdir.startswith("mkdir -p "))
        self.assertEqual(len(jobs), len(self.prefixes) + 1)
        for command in jobs:
            self.assertTrue(command.startswith("sbatch --parsable "))
            self.assertIn("--exclude=fixture", command)
            self.assertIn(",DRY_RUN=no,", command)
        for prefix, command in zip(self.prefixes, jobs):
            self.assertIn("RELATIVE_PREFIX=" + prefix + ",", command)
            self.assertIn("CONVERT_FILES=yes", command)
            self.assertIn("WRITE_MANIFESTS=no", command)
        self.assertIn("--dependency=afterok:8001:8002:8003", jobs[-1])
        self.assertIn("CONVERT_FILES=no", jobs[-1])
        self.assertIn("WRITE_MANIFESTS=yes", jobs[-1])

    def test_explicit_one_job_modes(self):
        for mode, convert in [("single", "yes"), ("validate_only", "no")]:
            with self.subTest(mode=mode):
                self.calls = self.root / mode
                result = self.invoke(DRY_RUN="no", SUBMIT_MODE=mode, EXCLUDE_NODES="fixture")
                self.assertEqual(result.returncode, 0, result.stderr)
                mkdir, job = self.calls.read_text().splitlines()
                self.assertTrue(mkdir.startswith("mkdir -p "))
                self.assertTrue(job.startswith("sbatch --parsable "))
                self.assertIn("CONVERT_FILES=" + convert, job)
                self.assertNotIn("--dependency=", job)


if __name__ == "__main__":
    unittest.main()
