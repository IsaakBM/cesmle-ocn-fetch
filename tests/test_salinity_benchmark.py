#!/usr/bin/env python3
# ==============================================================================
#  Check exact salinity donor selection, top fill and benchmark evidence
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Offline, disposable synthetic files only.
#
#  python3 -IB tests/test_salinity_benchmark.py -v
#  Read the pinned addition script and compare both local paths. No job calls.
# ==============================================================================

"""Verify the algorithm and independently challenge the comparison rules."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/tools"))
try:
    import benchmark_salinity as bench
except ModuleNotFoundError as exc:
    if exc.name not in ("netCDF4", "xarray", "numpy"):
        raise
    raise unittest.SkipTest("Requires NumPy, xarray and netCDF4") from exc


np = bench.np
coastal = bench.coastal


# ==============================================================================
#  1. Exercise both pinned and adapted routines before output encoding
# ==============================================================================

def kernel(program):
    text = program.decode()
    code = text[text.index("_fill_geometry_cache = {}"):text.index("def fill_slice_require_complete(")]
    scope = dict(np=np)
    exec(code, scope)
    return scope["fill_slice_distance_weighted"], scope["build_fill_geometry"]


class Coastal(unittest.TestCase):
    def test_exact_donor_search(self):
        programs = coastal.programs()
        old, geometry = kernel(programs["original"])
        new, _ = kernel(programs["optimized"])
        rng = np.random.default_rng(1379250)
        for steps in (1, 3, 12):
            for donors in (1, 4, 100):
                data = rng.normal(size=(14, 19))
                data[rng.random(data.shape) < 0.56] = np.nan
                wet = rng.random(data.shape) > 0.24
                before = data.copy()
                expected, count = old(data, wet, geometry(steps, 2.0), donors)
                observed, n = new(data, wet, geometry(steps, 2.0), donors)
                self.assertEqual(count, n)
                np.testing.assert_array_equal(observed, expected)
                np.testing.assert_array_equal(data, before)

    def test_repaired_and_dry_cells_cannot_donate(self):
        fill, geometry = kernel(coastal.programs()["optimized"])
        data = np.array([[7., np.nan, np.nan, 99.]])
        wet = np.array([[True, True, True, False]])
        out, n = fill(data, wet, geometry(1, 2.), 4)
        np.testing.assert_array_equal(out, [[7., 7., np.nan, 99.]])
        self.assertEqual(n, 1)

    def test_top_does_not_fill_an_interior_gap(self):
        field = np.array([[np.nan, np.nan, np.nan], [np.nan, 0, np.nan],
                          [3, np.nan, np.nan], [4, 5, np.nan]])
        self.assertEqual(coastal.fill_top_columns(field), (3, 1))
        np.testing.assert_array_equal(field, [[3, 0, np.nan], [3, 0, np.nan],
                                              [3, np.nan, np.nan], [4, 5, np.nan]])
        self.assertEqual(coastal.fill_top_columns(field[:, 2:]), (0, None))

    def test_changed_worker_is_refused(self):
        with patch.object(coastal, "WORKER", Path(__file__)), self.assertRaises(ValueError):
            coastal.programs()

    def test_counter_evidence_is_unique_and_complete(self):
        lines = [name + " : 0" for name in bench.COUNTERS]
        for bad in (lines[:-1], lines + lines[:1], [lines[0] + ".1", *lines[1:]]):
            with self.assertRaises(ValueError):
                bench.counters(bad)


# ==============================================================================
#  2. Verify real worker outputs and reject altered data and evidence
# ==============================================================================

class Benchmark(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.parent = Path(temporary.name).resolve()
        self.root = self.parent / "trial"

    def test_selection_and_scheduler_guards(self):
        with patch.dict(os.environ, SLURM_JOB_ID="1"), self.assertRaises(ValueError):
            bench.benchmark(self.root, 1)
        self.assertFalse(self.root.exists())
        for tile in ((0, 0, 0, 32), (3599, 0, 32, 32), (0, 0, 3601, 7200), (0, 0, 32, 32)):
            with self.assertRaises(ValueError):
                bench.subset(Path(__file__), self.root, tile, bench.PINS["baseline"])
        self.assertFalse(self.root.exists())

    def test_prepared_pair_requires_matching_bounded_shapes(self):
        self.root.mkdir(mode=0o700)
        bench.synthetic(self.root)
        for tile in ([0, 0, 3601, 7200], [0, 0, 64, 97]):
            with self.assertRaises(ValueError):
                bench._measure(self.root, 1, tile)
        self.assertFalse((self.root / "plan.json").exists())

    def test_bounded_crop_copies_raw_values(self):
        bench.synthetic(self.parent)
        source = self.parent / "baseline.nc"
        tile = self.parent / "subset.nc"
        with patch.object(bench, "SHAPE", (1, 50, 64, 96)):
            bench.subset(source, tile, (3, 9, 31, 45), bench.digest(source))
        with bench.nc.Dataset(source) as src, bench.nc.Dataset(tile) as dst:
            self.assertEqual(dst["so"].shape, (1, 50, 31, 45))
            for key, sl in (("depth", slice(None)), ("lon", slice(9, 54)), ("lat", slice(3, 34))):
                np.testing.assert_array_equal(src[key][sl], dst[key][:])
            bench.same_values(src["so"][:, :, 3:34, 9:54], dst["so"][:], "so")

    def test_worker_pair_and_exact_readback(self):
        report = bench.benchmark(self.root, 1)
        self.assertTrue(report["exact"])
        self.assertFalse(report["scientific_approval"])
        record = json.loads((self.root / "plan.json").read_text())
        self.assertEqual(record["programs"]["original"], coastal.ORIGINAL)
        self.assertEqual(report["grid"]["shape"], [1, 50, 64, 96])
        self.assertEqual(report["grid"]["missing"], 50 * 64 * 19.5)
        counts = report["pairs"][0]["optimized"]["counters"]
        self.assertEqual(counts["TOP LEVELS FILLED"], 128)
        self.assertEqual(counts["ANOMALY FALLBACK ZERO"], 28800)
        self.assertEqual(counts["OUTPUT BELOW CLIPPED"], 1)
        steps = (self.root / "01-optimized/progress.log").read_text()
        self.assertEqual(steps.count("[DEPTH]"), 100)
        base = self.root / "baseline.nc"
        relative = "result/so_subset_downscaled_2050-2060.nc"
        original = self.root / "01-original" / relative
        candidate = self.root / "01-optimized" / relative
        with bench.nc.Dataset(candidate) as dst, bench.nc.Dataset(base) as src:
            np.testing.assert_array_equal(dst["so"][..., 87:], src["so"][..., 87:])
            self.assertEqual(dst["so"][0, 0, 5, 21], 0)
            self.assertEqual(dst["so"][0, 1, 5, 21], src["so"][0, 1, 5, 21])
        for name, key, value in (("so", (0, 0, 5, 21), 1e-12),
                                 ("so", (0, 0, 5, 21), np.nan), ("lat", 0, -17.99)):
            with bench.nc.Dataset(candidate, "r+") as ds:
                old = ds[name][key]
                ds[name][key] = value
            with self.assertRaises(ValueError):
                bench.compare(base, original, candidate)
            with bench.nc.Dataset(candidate, "r+") as ds:
                ds[name][key] = old
        with self.assertRaises(FileExistsError):
            bench.benchmark(self.root, 1)


if __name__ == "__main__":
    unittest.main()
