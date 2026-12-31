#!/usr/bin/env python3
# ==============================================================================
#  Verify the offline source, processing and delivery handoffs
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. These fixtures cannot validate the science.
#
#  python3 -IB tests/test_paper_workflow.py -v
#  Set PAPER_NODE_TABLE to the saved Step 16 CSV. Read only local pins.
#  Temporary files hold mock source bytes, returns and accounting.
# ==============================================================================

"""Test the paper graph without launching tools or touching any real products."""

from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ocean_pipeline as paper
import paper_monitor as monitor


# ==============================================================================
#  1. Check coverage, selection and the scientific holds independently
# ==============================================================================

class Workflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if "PAPER_NODE_TABLE" not in os.environ:
            raise unittest.SkipTest("Select the saved Step 16 table with PAPER_NODE_TABLE")
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        for obj, name in ((subprocess, "Popen"), (socket.socket, "connect"), (os, "system"), (os, "execve")):
            stack.enter_context(patch.object(obj, name, side_effect=AssertionError("Offline only")))
        cls.local = paper.evidence(Path(os.environ["PAPER_NODE_TABLE"]))

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=monitor.TEMP)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        scope = patch.object(monitor, "TEMP", self.root)
        scope.start()
        self.addCleanup(scope.stop)
        self.options = dict(variable="so", model="IPSL-CM6A-LR", scenario="ssp245", window="2050-2060",
                            periods=["07", "whole", "DJF"], resolution="0p05")

    def graph(self, **changes):
        return paper.graph(self.local, {**self.options, **changes})

    def replay(self, pause=None, resume=None):
        return paper.workflow_replay(self.local, self.options, monitor, pause, resume)["simulation"]

    def test_every_field_and_grid(self):
        held = {"o2", "ph", "chl", "current_speed"}
        self.assertEqual(len(self.local.products), 12)
        for name, row in self.local.products.items():
            for grid in row["output_grids"].split("|"):
                with self.subTest(name=name, grid=grid):
                    graph = self.graph(variable=name, resolution=grid, model="all")
                    self.assertFalse(graph["production_enabled"])
                    self.assertEqual(bool(graph["blocked"]), name in held)
                    if name in held:
                        self.assertFalse(graph["tasks"])
                        continue
                    tasks = graph["tasks"]
                    self.assertEqual(len(graph["catalogue"]), 5)
                    self.assertTrue(graph["array"].endswith("%1"))
                    self.assertTrue(graph["hold"])
                    self.assertFalse(graph["requeue"])
                    stages = [t["stage"] for t in tasks.values()]
                    self.assertEqual(stages.count("prepare"), 5)
                    self.assertEqual(stages.count("change"), 15)
                    self.assertEqual(stages.count("member"), 15)
                    if name == "zooc":
                        self.assertEqual(set(stages), {"prepare", "change", "member", "delta_NetCDF",
                                                       "review_manifest"})
                        continue
                    self.assertEqual(stages.count("trusted_baseline"), 1)
                    self.assertEqual(stages.count("ensemble"), 1)
                    for task in tasks.values():
                        if task["stage"] == "ensemble":
                            self.assertEqual(len(task["needs"]), 5)
                            self.assertEqual({tasks[i]["model"] for i in task["needs"]}, set(graph["members"]))
                            self.assertEqual({tasks[i]["period"] for i in task["needs"]}, {"whole"})
                        if task["stage"] == "select_delivery":
                            self.assertEqual(task["selection"], "unbinned_surface" if name in
                                             {"zos", "mlotst", "siconc"} else "depths_to_600m")
                        if task["stage"] == "change":
                            self.assertEqual(task["unit_rule"], row["unit_rule"])

    def test_no_fallback_or_partial_attempt(self):
        for name in ("o2", "chl", "ph", "current_speed"):
            self.options.update(variable=name, periods=["whole"])
            with self.assertRaisesRegex(ValueError, "blocked"):
                self.replay()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_months_and_viewer(self):
        graph = self.graph()
        self.assertEqual(graph["period_groups"], {"103": "07", "4": "whole", "13": "DJF"})
        self.assertEqual(graph["months"]["historical"]["DJF"][0], "2005-12")
        self.assertEqual(graph["months"]["ssp245"]["DJF"][:3], ["2049-12", "2050-01", "2050-02"])
        self.assertEqual(graph["months"]["ssp245"]["DJF"][-1], "2060-02")
        self.assertEqual(len(graph["months"]["historical"]["whole"]), 108)
        self.assertEqual(len(graph["months"]["ssp245"]["whole"]), 132)
        self.assertEqual(len(graph["months"]["ssp245"]["07"]), 11)
        self.assertNotIn("COG", self.graph(periods=["DJF", "07"])["groups"].values())

    def test_source_gaps_duplicates_and_equal_size_edits(self):
        api = paper.paper_workflow
        calendar = paper.library(paper.ROOT / "scripts/tools/audit_climatology_source_coverage.py",
                                 paper.COVERAGE)
        filename = "so_Omon_A_historical_r1_gn_200501-200512.nc"
        path = self.root / filename
        path.write_bytes(b"aaaa")
        row = dict(filename=filename, member_id="r1", table_id="Omon", grid_label="gn",
                   url="offline/v1/" + filename, checksum_type="SHA256", checksum=sha256(b"aaaa").hexdigest())
        args = self.local.products["so"], "A", "r1", "historical", {calendar.month_index("2005-12")}, calendar
        for rows in ([], [row, row], [dict(row, member_id="wrong")], [dict(row, checksum="invalid")]):
            with self.assertRaises(ValueError):
                api.select_files(rows, *args)
        files = {"A": {"historical": api.select_files([row], *args)}}
        api.verify_downloads(files, self.root, self.local.observer)
        old = path.stat()
        path.write_bytes(b"bbbb")
        os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, "Content mismatch"):
            api.verify_downloads(files, self.root, self.local.observer)


# ==============================================================================
#  2. Check durable handoffs across interrupted and repeated selections
# ==============================================================================

    def test_resume_and_manifest(self):
        paused = self.replay("verified")
        folder = Path(paused["fixture"])
        first = next(folder.glob("*.returned"))
        inode = first.stat().st_ino
        complete = self.replay()
        self.assertEqual(complete["result"], "complete")
        self.assertEqual(first.stat().st_ino, inode)
        self.assertEqual(complete["resume"], paused["resume"])
        self.assertEqual(complete["verified"], complete["simulated_order"])
        verified = complete["verified_tasks"]
        self.assertEqual(len(verified), len(list(folder.glob("*.released"))))
        self.assertEqual(complete["manifest"]["scientific_qc"], "pending")
        products = {p["format"]: p for p in complete["manifest"]["products"]}
        self.assertEqual(set(products), {"NetCDF", "GeoTIFF", "Parquet", "COG"})
        self.assertEqual(products["COG"]["groups"], ["4"])
        self.assertFalse(products["COG"]["include_counts"])
        seen = set()
        for index in verified:
            data = json.loads((folder / (index + ".returned")).read_bytes())["data"]
            item = json.loads(data["output"])
            self.assertTrue(set(item["inputs"]) <= seen)
            self.assertEqual(item["inputs"], {k: verified[k]["sha256"] for k in item["task"]["needs"]})
            if item["task"]["stage"] in products:
                self.assertEqual(data["checkpoint"]["preflight"]["environment"], "ocean-delivery")
            seen.add(index)
        before = {p: (p.stat().st_ino, p.read_bytes()) for p in folder.iterdir()}
        self.assertEqual(self.replay(resume=complete["resume"]), complete)
        self.assertEqual(self.replay(), complete)
        self.assertEqual(before, {p: (p.stat().st_ino, p.read_bytes()) for p in folder.iterdir()})

    def test_unresolved_return_does_not_admit_successor(self):
        self.replay("returned")
        for _ in range(2):
            report = self.replay()
            self.assertEqual(report["result"], "withheld")
            self.assertEqual(len(report["simulated_order"]), 1)
            self.assertNotIn("manifest", report)

    def test_accounting_resumes_and_damaged_upstream_stops(self):
        self.replay("accounted")
        report = self.replay("verified")
        folder = Path(report["fixture"])
        self.assertEqual(len(report["verified"]), 1)
        output = next(folder.glob("*.returned"))
        old = output.stat()
        raw = output.read_bytes()
        self.assertIn(b"passed", raw)
        output.chmod(0o600)
        output.write_bytes(raw.replace(b"passed", b"failed", 1))
        output.chmod(0o400)
        os.utime(output, ns=(old.st_atime_ns, old.st_mtime_ns))
        with self.assertRaises(ValueError):
            self.replay()
        self.assertEqual(len(list(folder.glob("*.released"))), 1)
        self.assertTrue((folder / "stopped").exists())

    def test_drift_and_order_cannot_allocate_fresh_work(self):
        report = self.replay("verified")
        with patch.object(paper, "workflow_scripts", return_value={"different": "bundle"}):
            with self.assertRaises(ValueError):
                self.replay()
        self.options["periods"].reverse()
        with self.assertRaises(ValueError):
            self.replay()
        self.assertEqual(len(list(self.root.iterdir())), 1)
        self.assertEqual(len(list(Path(report["fixture"]).glob("*.released"))), 1)


if __name__ == "__main__":
    unittest.main()
