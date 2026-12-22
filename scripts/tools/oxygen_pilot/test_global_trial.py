"""Tiny end-to-end global harness fixture without cluster access or submission."""
import csv
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import netCDF4 as nc
import numpy as np

import global_trial as g
from test_regional import REGION, fixture


class GlobalTests(unittest.TestCase):
    def test_gate(self):
        good = "\n".join(f"1365180_{i}|pilot245|COMPLETED|0:0" for i in range(12))
        own = f"7|o2-global-trial|RUNNING|{g.NODE}"
        g.check_queue(good, "", None)
        g.check_queue(good, own, "7")
        for records, queue in [(good, ""), (good, own.replace("11.", "13.")),
                               (good, own+"\n8|delta_month|PENDING|"),
                               (good+"\n"+good.splitlines()[0], own),
                               (good.replace("COMPLETED", "RUNNING", 1), own),
                               (good.replace("0:0", "1:0", 1), own)]:
            with self.assertRaises(ValueError):
                g.check_queue(records, queue, "7")

    def test_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, TMPDIR=tmp):
            root = Path(tmp)/"scratch"
            root.mkdir()
            sources = Path(tmp)/"input"
            fixture(sources)
            inputs = g.r.inventory(sources, REGION, 4)
            fine, coarse = g.r.stage(root, REGION, inputs)
            fine.rename(root/"0p05.txt")
            coarse.rename(root/"0p25.txt")
            # Keep the bottom wet without any projected donors. Give every
            # column a shallow source so no top fill can reach the interior gap.
            for var in ("o2", "thetao"):
                with nc.Dataset(root/f"{var}.nc", "r+") as ds:
                    ds[var][0, 3] = ds[var][0, 1]
            for i, model in enumerate(g.MODELS):
                for name in ("historical", "future"):
                    with nc.Dataset(root/model/f"{name}.nc", "r+") as ds:
                        ds["o2"][0, 1] = .1 if name == "historical" else .05 + i*.01
                        ds["o2"][0, 2] = 0. if i == 0 else np.ma.masked
            report = dict(models={}, coverage={})
            g.compute(root, report)
            self.assertEqual(len(report["models"]), 5)
            for res in g.GRIDS:
                self.assertGreater(report["coverage"][res]["n0"], 0)
                self.assertGreater(report["coverage"][res]["n1"], 0)
                with (root/f"coverage-{res}.csv").open() as f:
                    for row, n in zip(csv.DictReader(f), (5, 5, 1, 0), strict=True):
                        self.assertEqual(row["wet"], row[f"n{n}"])
            dest = Path(tmp)/"private"
            dest.mkdir()
            self.assertGreater(g.publish(root/"products", dest), 0)
            self.assertEqual(len(json.loads((dest/"checksums.json").read_text())), 18)
            self.assertFalse((dest/"COMPLETE").exists())
            for model in g.MODELS:
                self.assertFalse((root/model/"filled").exists())


if __name__ == "__main__":
    unittest.main()
