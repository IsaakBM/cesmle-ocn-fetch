"""Unit tests plus an optional independent check of the locally sampled fields."""
import csv
import math
import os
from pathlib import Path
import unittest

from compare import candidates, compare, ensemble, factor, member


class OxygenTests(unittest.TestCase):
    def test_unit_guard(self):
        for unit in ("mol/m³", "mol m-3"):
            self.assertEqual(factor(unit), 1000)
        for unit in ("mmol/m³", "mmol m-3"):
            self.assertEqual(factor(unit), 1)
        for unit in (None, "", "umol/kg", "Mmol m-3", "mol m-2"):
            with self.assertRaises(ValueError):
                factor(unit)

    def test_matching_units_and_scale_once(self):
        row = dict(model="test", slice="annual", depth_m=318, lat=-55, lon=-79,
                   baseline=300, historical=0.25, future=0.23, delta=-0.02,
                   baseline_unit="mmol m-3", historical_unit="mol m-3",
                   future_unit="mol m-3", delta_unit="mol m-3")
        self.assertEqual(member(row)["raw"], 280)
        row.update(delta=-20, delta_unit="mmol m-3")
        self.assertEqual(member(row)["raw"], 280)
        row.update(delta_unit="mol m-3")
        with self.assertRaisesRegex(ValueError, "Delta mismatch"):
            member(row)

    def test_negative_and_positive_declines(self):
        r = candidates(2, 20, 5, -15)
        self.assertEqual((r["raw"], r["floored"], r["limited"]), (-13, 0, .5))
        self.assertEqual(r["below_zero"], 1)
        r = candidates(10, 20, 15, -5)
        self.assertEqual((r["floored"], r["limited"], r["changed_nonnegative"]), (5, 7.5, 1))
        self.assertEqual(candidates(20, 10, 5, -5)["limited"], 15)
        self.assertEqual(candidates(2, 0, 2, 2)["limited"], 4)
        self.assertEqual(candidates(0, 10, 0, -10)["limited"], 0)

    def test_negative_only_boundary(self):
        # Same model and baseline. The cutoff itself must remain exactly zero.
        for change in (-2.01, -2.0, -1.99, 0., 3.):
            r = candidates(2., 10., 10.+change, change)
            expected = 2.*(10.+change)/10. if change < -2. else 2.+change
            self.assertAlmostEqual(r["negative_only"], expected)
            self.assertEqual(r["below_zero"], change < -2.)
        self.assertEqual(candidates(2, 0, 1, 1)["negative_only"], 3)
        self.assertEqual(candidates(2, 3, 0, -3)["negative_only"], 0)
        self.assertNotIn("negative_only", candidates(0, 1, -1, -2))

    def test_cutoff_pairs(self):
        from three_way import boundaries

        def point(lon, change):
            return dict(model="sample", slice="annual", lat=-10, lon=lon, depth_m=318,
                        **candidates(2., 10., 10.+change, change))

        rows = [point(-94, -1.99), point(-93, -2.01), point(-91, -1.)]
        crossing, = boundaries(rows)
        self.assertEqual(crossing["negative_only_reversed"], 1)
        self.assertEqual(crossing["limited_reversed"], 0)
        self.assertEqual(crossing["floored_reversed"], 0)

    def test_invalid_and_sparse(self):
        invalid = candidates(math.nan, 3, 1, -2)
        self.assertEqual(invalid["status"], "missing")
        self.assertEqual(candidates(1, 3, -1, -4)["status"], "negative_input")
        cell = ensemble(("annual", 318, -1, -90), [invalid, candidates(1, 3, 1, -2)])
        self.assertEqual(cell["n"], 1)
        self.assertIsNone(cell["limited_sd"])
        self.assertIsNone(ensemble(("annual", 318, -1, -90), [invalid])["floored_mean"])

    def test_incomplete_sample(self):
        with self.assertRaisesRegex(ValueError, "incomplete sample"):
            compare([])

    @unittest.skipUnless(os.environ.get("O2_SAMPLES"), "requires local pilot CSV")
    def test_samples(self):
        import numpy as np

        source = Path(os.environ["O2_SAMPLES"])
        with source.open() as stream:
            rows = list(csv.DictReader(stream))
        with source.with_name("members.csv").open() as stream:
            results = list(csv.DictReader(stream))
        with source.with_name("ensembles.csv").open() as stream:
            cells = list(csv.DictReader(stream))
        self.assertEqual((len(rows), len(results), len(cells)), (15360, 15360, 3072))

        names = ["raw", "floored", "limited"]
        if "negative_only" in results[0]:
            names.append("negative_only")

        def key(row):
            return row["slice"], float(row["depth_m"]), int(row["lat"]), int(row["lon"])

        # Reconstruct from the model climatologies alone, independent of stored deltas.
        data = {(key(r), r["model"]): r for r in rows}
        methods, controls = {}, {}
        for r in results:
            source_row = data[key(r), r["model"]]
            b = float(source_row["baseline"])
            h, f = (1000 * float(source_row[k]) for k in ("historical", "future"))
            if not np.isfinite([b, h, f, float(source_row["delta"])]).all():
                self.assertEqual(r["status"], "missing")
                continue
            raw = b + f - h
            values = [raw, max(0., raw), b * f / h if f < h and b < h else raw]
            if "negative_only" in names:
                values.append(b*f/h if raw < 0 else raw)
                self.assertEqual(r["negative_only"], r["limited"] if float(r["raw"]) < 0 else r["raw"])
            np.testing.assert_allclose([float(r[k]) for k in names],
                                       values, atol=2e-6, rtol=0)
            methods.setdefault(key(r), []).append(values)
            controls[key(r), r["model"]] = values[0]
        for cell in cells:
            values = methods.get(key(cell), [])
            self.assertEqual(len(values), int(cell["n"]))
            for i, name in enumerate(names):
                if values:
                    v = np.array(values)[:, i]
                    self.assertAlmostEqual(float(cell[name + "_mean"]), v.mean(), delta=2e-6)
                if len(values) > 1:
                    self.assertAlmostEqual(float(cell[name + "_sd"]), v.std(ddof=1), delta=3e-6)
                else:
                    self.assertFalse(cell[name + "_sd"])
        self.assertAlmostEqual(controls[("annual", 318.127, -55, -79), "MPI-ESM1-2-LR"], 276.884469, places=5)
        self.assertAlmostEqual(controls[("annual", 318.127, -10, -91), "CNRM-ESM2-1"], -11.737816, places=5)


if __name__ == "__main__":
    unittest.main()
