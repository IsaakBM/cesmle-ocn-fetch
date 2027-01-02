#!/usr/bin/env python3
# ==============================================================================
#  Test baseline-aware salinity comparison and metadata-preserving replay
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Offline synthetic NetCDF files only.
#
#  python3 -IB tests/test_salinity_coverage.py -v
#  Each test uses private temporary files. No scheduler or production data.
# ==============================================================================

"""Check an independent analytic grid and both worker paths with real readback."""

from contextlib import ExitStack
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/tools"))
try:
    import check_salinity_coverage as check
    import replay_salinity_metadata as replay
except ModuleNotFoundError as exc:
    if exc.name not in ("numpy", "netCDF4", "xarray"):
        raise
    raise unittest.SkipTest("Requires NumPy, netCDF4 and xarray") from exc


bench, nc, np = check.bench, check.nc, check.np
SHAPE = (1, 50, 65, 3)


class Coverage(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def grid(self, name):
        # One valid zero, a dry column and a last strip of just one row.
        path = self.root / (name + ".nc")
        with nc.Dataset(path, "w") as ds:
            for dim, size in zip(bench.AXES, SHAPE):
                ds.createDimension(dim, size)
                ds.createVariable(dim, "f8", (dim,))[:] = np.arange(size)
            ds["depth"][-1] = 5727.9169921875
            field = ds.createVariable("so", "f8", bench.AXES, fill_value=-9999.)
            field[:, :-1, :, :2] = 35
            field[0, 0, 0, 0] = 0
        return path

    def planes(self, edit=None):
        with ExitStack() as stack:
            stack.enter_context(patch.object(bench, "SHAPE", SHAPE))
            datasets = [stack.enter_context(nc.Dataset(self.grid(name), "r+"))
                        for name in ("baseline", "reference", "candidate")]
            if edit:
                edit(*datasets)
            check.check_grid(datasets)
            return check.compare_planes(*datasets)

    def test_counts_cross_strip_and_empty_plane(self):
        result = self.planes()
        self.assertTrue(result["coverage_passed"] and result["exact_on_support"])
        self.assertEqual(result["totals"]["valid"], 49 * 130)
        self.assertEqual(result["totals"]["missing"], 49 * 65 + 195)
        self.assertEqual(result["totals"]["zeros"], 1)
        last = result["by_depth"][49]
        self.assertEqual(last["coverage"], "no baseline support")
        self.assertEqual(last["valid"], 0)
        self.assertIsNone(last["max_abs"])

    def test_incomplete_or_unknown_receipts_cannot_pass(self):
        self.assertEqual(check.coverage_status(3, 130, None), "unverified")
        self.assertEqual(check.coverage_status(49, 0, None), "unverified")
        self.assertEqual(check.coverage_status(49, 0, False), "failed")
        (self.root / "evidence.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "Unknown evidence"):
            check.review_receipts(self.root, self.root)

    def test_fail_closed_on_empty_or_displaced_support(self):
        def shifted(base, left, right):
            for ds in left, right:
                ds["so"][0, 5, 64, 0] = -9999.
                ds["so"][0, 5, 64, 2] = 35

        def other_empty(*datasets):
            for ds in datasets:
                ds["so"][0, 48] = -9999.

        def deepest_wet(*datasets):
            for ds in datasets:
                ds["so"][0, 49, 0, 0] = 35

        def invented(base, left, right):
            right["so"][0, 49, 0, 0] = 0

        for edit in (shifted, other_empty, deepest_wet, invented):
            with self.subTest(edit=edit.__name__):
                result = self.planes(edit)
                self.assertFalse(result["coverage_passed"] or result["exact_on_support"])
                if edit is shifted:
                    self.assertEqual(result["totals"]["mask_changes"], 0)
                    self.assertEqual(result["totals"]["candidate_mask_changes"], 2)

    def test_values_and_coordinates(self):
        def rounding(base, left, right):
            right["so"][0, 3, 64, 1] = np.nextafter(35., 36.)

        def negative(base, left, right):
            for ds in left, right:
                ds["so"][0, 3, 64, 1] = -1

        def nonfinite(base, left, right):
            right["so"][0, 1, 0, 0] = np.inf

        def undeclared(base, left, right):
            right["so"][0, 1, 0, 0] = np.nan

        def wrong_depth(*datasets):
            for ds in datasets:
                ds["depth"][-1] = 5728

        def reordered(base, left, right):
            right["lat"][:] = right["lat"][::-1]

        for edit in (rounding, negative):
            result = self.planes(edit)
            self.assertTrue(result["coverage_passed"])
            self.assertFalse(result["exact_on_support"])
        for edit in (nonfinite, undeclared, wrong_depth, reordered):
            with self.subTest(edit=edit.__name__), self.assertRaises(ValueError):
                self.planes(edit)

    def test_input_identity_and_checksum(self):
        path = self.grid("base")
        pins = {"a": bench.digest(path)}
        with self.assertRaisesRegex(ValueError, "Repeated"):
            check.identities(dict(a=path, b=path), dict(pins, b=pins["a"]))
        with nc.Dataset(path, "r+") as ds:
            ds["so"][0, 0, 0, 0] = 1
        with self.assertRaisesRegex(ValueError, "Changed"):
            check.identities({"a": path}, pins)

    def test_both_replays_against_frozen_reference(self):
        # Model the target mask without the benchmark's deliberate shallow extension.
        bench.synthetic(self.root)
        base, delta = (self.root / name for name in ("baseline.nc", "anomaly.nc"))
        for path in (base, delta):
            with nc.Dataset(path, "r+") as ds:
                ds["depth"][-1] = 5727.9169921875
                if path == base:
                    ds.history = "synthetic baseline"
                    ds["so"][0, :2, :, 12] = 34
                    ds["so"][0, -1] = np.nan
                else:
                    ds.setncatts(dict(source_id="IPSL-CM6A-LR", experiment_id="ssp245",
                                      variant_label="r1i1p1f1", climatology_selected_timesteps=132,
                                      climatology_window_start="2050-01-01",
                                      climatology_window_end="2060-12-31"))
                    ds.createDimension("bnds", 2)
                    ds.createVariable("climatology_bnds", "f8", ("time", "bnds"))[:] = [[0, 4017]]
                    ds["time"].climatology = "climatology_bnds"

        reference, prior = bench.run(self.root / "prior", bench.coastal.programs()["original"])
        with nc.Dataset(reference, "r+") as ds:
            ds["so"].delncattr("units")
        # Fixture hashes, shape and expected counters exist only in this test.
        pins = dict(baseline=bench.digest(base), anomaly=bench.digest(delta))
        counts = {key: prior["counters"][key] for key in check.HISTORICAL}
        harness = replay.local_harness()
        with patch.object(bench, "PINS", pins), patch.object(bench, "SHAPE", (1, 50, 64, 96)), \
                patch.object(check, "REFERENCE", bench.digest(reference)), patch.object(check, "HISTORICAL", counts):
            for arm, program in harness.coastal.programs().items():
                folder = self.root / arm
                candidate, info = harness.run(folder, program)
                paths = dict(baseline=base, anomaly=delta, reference=reference, candidate=candidate,
                             log=folder / "worker.log")
                args = [check.__file__, "files", "--candidate-sha256", info["output_sha256"],
                        "--log-sha256", info["log_sha256"]]
                for key, path in paths.items():
                    args.extend(["--" + key, str(path)])
                with patch.object(sys, "argv", args), patch.object(sys, "stdout", io.StringIO()) as stdout:
                    self.assertEqual(check.main(), 0)
                    report = json.loads(stdout.getvalue())
                self.assertTrue(report["coverage_passed"] and report["exact_on_support"])
                self.assertEqual(report["metadata"]["candidate_issues"], [])
                self.assertTrue(report["metadata"]["anomaly_bounds_conflict"])
                self.assertEqual(report["status"], "WITHHELD")
                self.assertFalse(report["publication"] or report["scientific_approval"])
                self.assertEqual(report["by_depth"][49]["valid"], 0)
                self.assertEqual(info["counters"], prior["counters"])

            with nc.Dataset(candidate, "r+") as ds:
                ds["depth"].delncattr("positive")
                ds["time_bnds"][0, 1] -= 1
            report = check.compare(paths, bench.digest(candidate), info["log_sha256"])
            self.assertTrue(report["exact_on_support"])
            self.assertFalse(report["comparison_passed"])
            self.assertEqual(report["metadata"]["candidate_issues"], ["depth.positive", "candidate time"])
            with patch.dict(check.HISTORICAL, {"OUTPUT BELOW CLIPPED": 999}):
                self.assertFalse(check.qc_passed(info["counters"]))
            self.assertEqual(pins, {"baseline": bench.digest(base), "anomaly": bench.digest(delta)})


if __name__ == "__main__":
    unittest.main()
