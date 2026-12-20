"""Validate time windows, unit conversion, masks and scores without cluster access."""
import csv
import os
from pathlib import Path
import unittest

import numpy as np

from compare import candidates
from validate_history import (METHODS, SEASONS, SLICES, SPLITS, climatology,
                              edges, indices, load, predict)


class HistoryTests(unittest.TestCase):
    def test_nonoverlap(self):
        self.assertEqual(indices(2006, 1, "DJF").tolist(), [[0, 1, 2]])
        self.assertEqual(indices(2011, 1, "DJF").tolist(), [[60, 61, 62]])
        for start, end, size in SPLITS.values():
            for token in SLICES:
                a, b = indices(start, size, token), indices(end, size, token)
                self.assertLess(a.max(), b.min())
                self.assertGreaterEqual(a.min(), 0)
                self.assertLessEqual(b.max(), 108)

    def test_weights_and_missing(self):
        days = np.array([[31, 31, 28], [30, 30, 30]])
        x = np.zeros((2, 3, 1, 1, 1))
        x[:, 2] = 90
        data = {"oxygen": x, "days": days}
        np.testing.assert_allclose(climatology(data, 2006, 1, "DJF").ravel(), [28, 30])
        x[0, 1] = np.nan
        self.assertTrue(np.isnan(climatology(data, 2006, 1, "DJF")[0]).all())

    def test_edges(self):
        coords = np.array([0, 50, 100, 200])
        x = np.array([2., 3., 10., 30.])
        self.assertEqual(edges(x, x*0, np.array([1, 1, 0, 1], bool), 0, coords), 2)
        self.assertIsNone(edges(x, x*0, np.zeros_like(x, bool), 0, coords))

    def test_transfers(self):
        b = np.array([1., 10., 0., 3., 0.])
        h = np.array([5., 12., 1., 0., 0.])
        f = np.array([1., 11., 0., 1., 0.])
        raw, floor, limited, changed = predict(b, h, f)
        np.testing.assert_allclose(raw, [-3, 9, -1, 4, 0])
        np.testing.assert_allclose(floor, [0, 9, 0, 4, 0])
        np.testing.assert_allclose(limited, [.2, 10*11/12, 0, 4, 0])
        self.assertEqual(changed.tolist(), [True, True, True, False, False])

    @unittest.skipUnless(os.getenv("O2_HISTORY"), "requires cached samples and scores")
    def test_cached(self):
        root = Path(os.environ["O2_HISTORY"])
        data = load(root/"months.npz")
        with (root/"ensemble.csv").open() as f:
            scores = {(r["split"], r["period"], r["method"]): r
                      for r in csv.DictReader(f) if r["panel"] == "all"}
        with np.load(root/"validation.npz") as out:
            for split, (start, end, size) in SPLITS.items():
                for token in SLICES:
                    key = split+"_"+token
                    x, valid = out[key], out[key+"_valid"]
                    # Rebuild the means from the original dates using separate indexing.
                    for first, offset in [(start, 0), (end, 6)]:
                        years = []
                        for yr in range(first, first+size):
                            dates = [(yr*100+m if m else (yr-1)*100+12) for m in SLICES[token]]
                            idx = np.isin(data["months"], dates)
                            vals = data["oxygen"][:, idx]
                            years.append(np.array([np.average(v, axis=0, weights=w if token in SEASONS
                                                              else None)
                                                   for v, w in zip(vals, data["days"][:, idx])]))
                        np.testing.assert_allclose(x[offset:offset+6], np.mean(years, axis=0), equal_nan=True)
                    np.testing.assert_array_equal(valid, (np.isfinite(x[:12]) & (x[:12] >= 0)).all(axis=0))
                    a = x[:, valid]
                    for i in range(5):
                        for j in range(0, a.shape[1], 37):
                            b, h, f = a[0, j], a[1+i, j], a[7+i, j]
                            check = candidates(b, h, f, f-h)
                            self.assertAlmostEqual(check["floored"], a[17+i, j])
                            self.assertAlmostEqual(check["limited"], a[22+i, j])
                    predictions = [a[0], a[17:22].mean(0), a[22:].mean(0)]
                    if key+"_negative_only" in out:
                        new = out[key+"_negative_only"][:, valid]
                        np.testing.assert_array_equal(new, np.where(a[12:17] < 0, a[22:27], a[12:17]))
                        predictions.append(new.mean(0))
                    for name, prediction in zip(METHODS, predictions):
                        score = scores[split, token, name]
                        self.assertEqual(int(score["n"]), len(prediction))
                        self.assertAlmostEqual(float(score["mae"]), np.mean(abs(prediction-a[6])))
                        self.assertAlmostEqual(float(score["bias"]), np.mean(prediction-a[6]))


if __name__ == "__main__":
    unittest.main()
