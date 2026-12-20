"""Offline tests for the independent profile comparison."""
import csv
import os
from pathlib import Path
import unittest

import numpy as np

from compare import MODELS
from validate_observations import bracket, climatology, match, summary


class ObservationTests(unittest.TestCase):
    def test_dates(self):
        self.assertEqual(climatology("2012-12-03", "month"), "month_12")
        self.assertEqual(climatology("2012-12-03", "season"), "DJF")
        self.assertEqual(climatology("2014-03-01", "season"), "MAM")
        self.assertIsNone(climatology("2014-12-01", "season"))

    def test_no_extrapolation_or_fill(self):
        grid = np.array([0., 1.])
        with self.assertRaises(ValueError):
            bracket(grid, -1)
        a = np.arange(4.).reshape(1, 1, 2, 2)
        mask = np.ones((1, 2, 2), bool)
        row = dict(k=0, iy=0, ix=0, lat=.5, lon=.5, source="GP16")
        self.assertAlmostEqual(match(a, mask, (grid, grid), row)[0], 1.5)
        mask[0, 1, 1] = False
        self.assertIsNone(match(a, mask, (grid, grid), row))

    def test_grouping(self):
        row = dict(unit="u", platform="a", cast="a", baseline=3)
        for i, name in enumerate(MODELS):
            row[name+"_raw"] = -1 if not i else 4
            row[name+"_floored"] = 0 if not i else 4
            row[name+"_limited"] = 2 if not i else 4
        rows = [dict(row, observed=1), dict(row, observed=5, cast="b")]
        score = {s["panel"]: s for s in summary(rows)}
        self.assertEqual(score["all"]["n"], 1)
        self.assertAlmostEqual(score["negative_members"]["limited_mae"], 1)
        self.assertAlmostEqual(score["affected"]["floor_mae"], .2)
        self.assertAlmostEqual(score["affected"]["negative_only_mae"], .6)
        self.assertEqual(list(summary(rows, "profiles"))[0]["n"], 2)

    @unittest.skipUnless(os.getenv("O2_OBS"), "requires local observation matches")
    def test_scores(self):
        root = Path(os.environ["O2_OBS"])
        with (root/"matched.csv").open() as f:
            rows = [r for r in csv.DictReader(f) if r["frequency"] == "month" and r["source"] == "Argo1"]
        with (root/"scores.csv").open() as f:
            scores = {r["panel"]: r for r in csv.DictReader(f)
                      if r["frequency"] == "month" and r["source"] == "Argo1" and r["weighting"] == "balanced"}
        grouped = {}
        with np.load(root.parent/"oxygen_history"/"validation.npz") as data:
            for month in range(1, 13):
                cube = data[f"primary_month_{month:02d}"]
                for r in rows:
                    if int(r["date"][5:7]) != month:
                        continue
                    self.assertAlmostEqual(float(r["observed"]), float(r["umol_kg"])*float(r["density"])/1000)
                    self.assertLessEqual(abs(float(r["z"])-float(r["level"])), 10)
                    i, j, k = [int(r[n]) for n in ("iy", "ix", "k")]
                    self.assertLessEqual(abs(float(r["lat"])-data["lat"][i]), .5)
                    self.assertLessEqual(abs(float(r["lon"])-data["lon"][j]), .5)
                    key = (r["date"][:7], i, j, k)
                    x = cube[:, k, i, j]
                    grouped.setdefault(key, (x, []))[1].append(float(r["observed"]))
                    for offset, field in [(12, "raw"), (17, "floored"), (22, "limited")]:
                        np.testing.assert_allclose([float(r[m+"_"+field]) for m in MODELS],
                                                   x[offset:offset+5], rtol=1e-12)
        values = np.stack([x for x, group in grouped.values()])
        obs = np.array([np.mean(group) for x, group in grouped.values()])
        negative = values[:, 12:17] < 0
        treatments = [("floor", values[:, 17:22]), ("limited", values[:, 22:27])]
        if "negative_only_mae" in scores["all"]:
            b, h, f = values[:, :1], values[:, 1:6], values[:, 7:12]
            predicted = b + (f-h)
            np.divide(b*f, h, out=predicted, where=negative)
            treatments.append(("negative_only", predicted))
        for method, v in treatments:
            err = np.abs(v.mean(1)-obs)
            for label, errors in [("all", err), ("affected", err[negative.any(1)]),
                                  ("negative_members", np.abs(v-obs[:, None])[negative])]:
                self.assertEqual(len(errors), int(scores[label]["n"]))
                self.assertAlmostEqual(errors.mean(), float(scores[label][method+"_mae"]))


if __name__ == "__main__":
    unittest.main()
