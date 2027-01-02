#!/usr/bin/env python3
# ==============================================================================
#  Verify salinity coordinates against the baseline and both frozen calculations
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Offline synthetic fixtures only.
#
#  python3 -IB tests/test_salinity_metadata.py -v
#  Writes private NetCDF pairs and CLI evidence in disposable test directories.
# ==============================================================================

"""Keep spatial metadata checks independent of identical loss in both arms."""

from hashlib import sha256
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/tools"))
try:
    import benchmark_salinity as bench
    import replay_salinity_metadata as replay
    from lib import salinity_metadata as metadata
except ModuleNotFoundError as exc:
    if exc.name not in ("netCDF4", "xarray", "numpy"):
        raise
    raise unittest.SkipTest("Requires NumPy, xarray and netCDF4") from exc


EXPECTED = {
    "lon": {"units": "degrees_east"},
    "lat": {"units": "degrees_north"},
    "depth": {"units": "m", "positive": "down"},
}


class SalinityMetadata(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        bench.synthetic(self.root)
        self.baseline = self.root / "baseline.nc"

    def test_opt_in_command(self):
        destination = self.root / "cli"
        command = [sys.executable, "-IB", replay.__file__, "--pairs", "1",
                   "--synthetic", "--destination", str(destination)]
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        plan = json.loads((destination / "plan.json").read_text())
        report = json.loads(result.stdout)
        self.assertEqual(report, json.loads((destination / "comparison.json").read_text()))
        self.assertEqual(report["plan_sha256"], bench.digest(destination / "plan.json"))
        self.assertTrue(report["exact"])
        self.assertFalse(report["publication"] or report["scientific_approval"])
        self.assertEqual((plan["atol"], plan["rtol"]), (0, 0))
        self.assertEqual(plan["benchmark"], replay.BENCHMARK)
        self.assertEqual(plan["module"], bench.digest(Path(metadata.__file__)))
        self.assertEqual(plan["programs"], {k: sha256(v).hexdigest()
                                            for k, v in metadata.programs().items()})
        for arm in plan["programs"]:
            path = destination / ("01-" + arm) / "result/so_subset_downscaled_2050-2060.nc"
            self.assertEqual(report["pairs"][0][arm]["output_sha256"], bench.digest(path))
            with bench.nc.Dataset(path) as ds:
                for name, attrs in EXPECTED.items():
                    for key, value in attrs.items():
                        self.assertEqual(ds[name].getncattr(key), value)
        self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)

    def test_parent_command_preserves_admission_and_input_pins(self):
        destination = self.root / "tile"
        command = [sys.executable, "-IB", replay.__file__, "--pairs", "1",
                   "--baseline", str(self.baseline), "--anomaly", str(self.root / "anomaly.nc"),
                   "--tile", "1402", "4286", "96", "128", "--destination", str(destination)]
        blocked = subprocess.run(command, env=dict(os.environ, SLURM_JOB_ID="1"), capture_output=True)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn(b"Local benchmark only", blocked.stderr)
        self.assertFalse(destination.exists())
        rejected = subprocess.run(command, capture_output=True)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn(b"Wrong whole-period source", rejected.stderr)
        self.assertFalse((destination / "plan.json").exists())

    def test_provider_is_private(self):
        harness = replay.local_harness()
        self.assertIs(harness.coastal, metadata)
        self.assertIs(bench.coastal, metadata.coastal)
        self.assertEqual(harness.PINS, bench.PINS)
        self.assertEqual(harness.SETTINGS, bench.SETTINGS)

    def test_paired_crop_with_fixture_parents(self):
        # Only this private in-process fixture has miniature parent dimensions
        # and matching fixture hashes. The command exposes no override for either.
        harness = replay.local_harness()
        destination = self.root / "paired"
        sources = {key: self.root / (key + ".nc") for key in bench.PINS}
        pins = {key: bench.digest(path) for key, path in sources.items()}
        args = [replay.__file__, "--baseline", str(sources["baseline"]),
                "--anomaly", str(sources["anomaly"]), "--tile", "3", "9", "31", "45",
                "--pairs", "1", "--destination", str(destination)]
        with patch.object(harness, "PINS", pins), patch.object(harness, "SHAPE", (1, 50, 64, 96)), \
                patch.object(sys, "argv", args), patch.object(sys, "stdout", io.StringIO()):
            harness.main()
        plan = json.loads((destination / "plan.json").read_text())
        report = json.loads((destination / "comparison.json").read_text())
        self.assertEqual(plan["parent_sha256"], pins)
        self.assertEqual(plan["tile"], [3, 9, 31, 45])
        self.assertEqual(report["grid"]["shape"], [1, 50, 31, 45])
        self.assertTrue(report["exact"])
        self.assertEqual(pins, {key: bench.digest(path) for key, path in sources.items()})

    def test_reject_invalid_parent_and_changed_output(self):
        with bench.xr.open_dataset(self.baseline) as src:
            snapshot = metadata.spatial_snapshot(src)
            for axis, attrs in EXPECTED.items():
                for key in attrs:
                    missing = src.copy(deep=True)
                    del missing[axis].attrs[key]
                    with self.assertRaises(ValueError):
                        metadata.spatial_snapshot(missing)
                    with self.assertRaises(ValueError):
                        metadata.check_spatial_coordinates(missing, snapshot)
                    missing[axis].attrs[key] = "unexpected"
                    with self.assertRaises(ValueError):
                        metadata.check_spatial_coordinates(missing, snapshot, restore=True)
                reversed_grid = src.isel({axis: slice(None, None, -1)})
                with self.assertRaises(ValueError):
                    metadata.check_spatial_coordinates(reversed_grid, snapshot, restore=True)

    def test_changed_program_is_not_adapted(self):
        for arm in ("original", "optimized"):
            altered = bench.coastal.programs()
            altered[arm] += b"\n"
            with patch.object(bench.coastal, "programs", return_value=altered):
                with self.assertRaises(ValueError):
                    metadata.programs()

    def test_reject_other_variables_and_periods_before_writes(self):
        for program in metadata.programs().values():
            for override in (dict(VAR="thetao"), dict(CLIMATOLOGY_MODE="seasonal")):
                result = subprocess.run(
                    ["/bin/bash", "-s"], input=program, cwd=self.root,
                    env=dict(bench.SETTINGS, **override), capture_output=True,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"Expected native whole-period salinity replay", result.stderr)
        self.assertFalse((self.root / "result").exists())
        self.assertFalse((self.root / "scratch").exists())

    def check_readback(self, previous, current):
        with bench.nc.Dataset(self.baseline) as parent, bench.nc.Dataset(previous) as old, \
                bench.nc.Dataset(current) as new:
            self.assertEqual(set(new.variables), set(old.variables))
            for axis, attrs in EXPECTED.items():
                bench.same_values(parent[axis][:], new[axis][:], axis)
                for key, expected in attrs.items():
                    self.assertEqual(parent[axis].getncattr(key), expected)
                    self.assertEqual(new[axis].getncattr(key), expected)

            # Compare every decoded value and mask, including time and its bounds.
            # Only the four spatial attributes may be added to the original file.
            for name in [None, *old.variables]:
                a, b = (old, new) if name is None else (old[name], new[name])
                self.assertEqual(set(b.ncattrs()), set(a.ncattrs()) | set(EXPECTED.get(name, {})))
                for key in a.ncattrs():
                    bench.np.testing.assert_array_equal(a.getncattr(key), b.getncattr(key))
                if name is not None:
                    self.assertEqual((a.dimensions, a.dtype), (b.dimensions, b.dtype))
                    bench.same_values(a[:], b[:], name)
            self.assertEqual(new["so"][0, 0, 5, 21], 0)
            self.assertTrue(bench.np.ma.getmaskarray(new["so"][0, -1]).all())

    def test_native_netcdf_matches_each_frozen_arm(self):
        # Mirror the unsupported deepest level without changing any acceptance rule.
        # The anomaly still has valid cells there.
        with bench.nc.Dataset(self.baseline, "r+") as parent:
            parent["so"][0, -1] = bench.np.nan
        with bench.nc.Dataset(self.root / "anomaly.nc") as anomaly:
            self.assertGreater(bench.np.ma.count(anomaly["so"][0, -1]), 0)
        frozen = bench.coastal.programs()
        adapted = metadata.programs()
        inputs = [self.baseline, self.root / "anomaly.nc"]
        before = [bench.digest(path) for path in inputs]
        outputs = {}
        for arm in ("original", "optimized"):
            subprocess.run(["/bin/bash", "-n"], input=adapted[arm], check=True)
            old, prior = bench.run(self.root / ("frozen-" + arm), frozen[arm])
            new, current = bench.run(self.root / arm, adapted[arm])
            self.assertEqual(prior["counters"], current["counters"])
            self.assertEqual(current["counters"]["OUTPUT BELOW CLIPPED"], 1)
            self.check_readback(old, new)
            outputs[arm] = new
        bench.compare(self.baseline, outputs["original"], outputs["optimized"])
        self.assertEqual(before, [bench.digest(path) for path in inputs])


if __name__ == "__main__":
    unittest.main()
