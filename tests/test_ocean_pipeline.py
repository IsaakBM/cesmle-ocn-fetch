#!/usr/bin/env python3
# ==============================================================================
#  Exercise the data paper planner and synthetic continuation decisions
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. No cluster or scientific jobs.
#
#  PAPER_NODE_TABLE=/path/to/step-16-grit-nodes.csv python3 -IB tests/test_ocean_pipeline.py -v
#  Reads the project, companion release and saved node summary. Uses memory
#  fixtures only. Blocks process launch and network connections during tests.
# ==============================================================================

"""Offline decisions for one held array with sparse scenario/window/period IDs."""

from contextlib import ExitStack
from copy import deepcopy
import os
from pathlib import Path
import socket
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ocean_pipeline as paper


# ==============================================================================
#  1. Exercise the inventory and unchanged release against real local pins
# ==============================================================================

class Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if "PAPER_NODE_TABLE" not in os.environ:
            raise unittest.SkipTest("Set PAPER_NODE_TABLE to the saved Step 16 CSV for these offline tests")
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        for obj, name in ((subprocess, "Popen"), (socket.socket, "connect"), (os, "system"), (os, "execve")):
            stack.enter_context(patch.object(obj, name, side_effect=AssertionError("Offline only")))
        cls.table = Path(os.environ["PAPER_NODE_TABLE"])
        cls.local = paper.evidence(cls.table)

    def request(self, **changes):
        args = dict(variable="thetao", model="IPSL-CM6A-LR", scenario="ssp245", window="2050-2060",
                    resolution="0p05", periods=["07", "whole", "DJF"])
        return paper.plan(self.local, **{**args, **changes})

    def test_inventory_routes(self):
        self.assertEqual(len(self.local.products), 12)
        for v, row in self.local.products.items():
            for grid in row["output_grids"].split("|"):
                with self.subTest(variable=v, grid=grid):
                    request = self.request(variable=v, resolution=grid)
                    self.assertEqual(request["product"]["method"], row["method"])
                    self.assertFalse(request["production_enabled"])
                    self.assertEqual(bool(request["blocked"]), v in ("ph", "o2", "chl", "current_speed"))
                    if request["blocked"]:
                        with self.assertRaisesRegex(ValueError, "blocked"):
                            paper.simulate(self.local, request)
                    elif v == "zooc":
                        self.assertNotIn("deferred", request)
                        self.assertFalse(any("transfer" in stage for stage in request["stages"]))
                    else:
                        self.assertEqual(request["deferred"]["environment"], "ocean-delivery")
                        self.assertEqual("match GLORYS depths" in request["stages"],
                                         v not in ("zos", "mlotst", "siconc"))

    def test_invalid_selection(self):
        for change in (dict(model="CESM"), dict(scenario="rcp85"), dict(window="2015-2025"),
                       dict(periods=["whole", "whole"]), dict(periods=["13"]), dict(variable="tob"),
                       dict(resolution="0p25"), dict(variable="zooc"), dict(periods=[])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.request(**change)

    def test_no_manual_unblocking_or_throttle_change(self):
        for request in (self.request(variable="o2"), self.request()):
            if request["blocked"]:
                request["blocked"].clear()
            else:
                request["array"] = "103,4,13%2"
            with self.assertRaisesRegex(ValueError, "differs"):
                paper.simulate(self.local, request)

    def test_historical_placement(self):
        candidates = self.local.binding["historical_candidates"]
        self.assertEqual(len(candidates), 10)
        self.assertIn("hpc-01", candidates)
        self.assertTrue(set(candidates).isdisjoint(paper.EXCLUDED | {"hpc-02", "hpc-12", "hpc-13", "hpc-15"}))
        raw = self.table.read_bytes()
        for altered in (raw.replace(b"rc3-", b"rc4-"), raw.replace(b",19,pass", b",18,pass"),
                        raw.replace(b",,19,", b",popcnt,19,")):
            with self.assertRaises(ValueError):
                paper.eligible(altered)

    def test_source_drift_and_scheduler_environment(self):
        targets = ("paper_products.csv", "pixi.lock", "pixi.toml", "submit_slurm.py",
                   "run_slurm.py", "oxygen_admission.py", self.table.name)
        original = Path.read_bytes
        for target in targets:
            def changed(path):
                raw = original(path)
                return raw[:-1] + bytes([raw[-1] ^ 1]) if path.name == target else raw

            with self.subTest(target=target), patch.object(Path, "read_bytes", changed), \
                    self.assertRaisesRegex(ValueError, "Changed evidence"):
                paper.evidence(self.table)
        with patch.dict(os.environ, SLURM_JOB_ID="123"), self.assertRaisesRegex(ValueError, "offline"):
            paper.evidence(self.table)


# ==============================================================================
#  2. Require independent execution, publication and scheduler evidence
# ==============================================================================

    def started(self):
        sim = paper.Simulation(self.local, self.request())
        self.assertEqual(sim.advance(*sim.sample()), "simulated release")
        return sim

    def returned(self):
        sim = self.started()
        sim.checkpoints["103"], sim.outputs["103"] = sim.record("103")
        return sim

    def stop(self, sim, queue, accounting):
        before = list(sim.trace)
        with self.assertRaises(ValueError):
            sim.advance(queue, accounting)
        self.assertEqual(sim.trace, before)
        with self.assertRaisesRegex(ValueError, "Stopped"):
            sim.advance(*sim.sample())

    def test_sparse_order_and_automatic_continuation(self):
        request = self.request()
        self.assertEqual(request["array"], "103,4,13%1")
        self.assertTrue(request["hold"])
        self.assertFalse(request["requeue"])
        self.assertEqual(request["nodes_per_element"], 1)
        self.assertEqual(request["tasks_per_element"], 1)
        self.assertEqual(request["deferred"]["viewer_groups"], ["4"])
        self.assertFalse(request["deferred"]["viewer_counts"])
        result = paper.simulate(self.local, request)
        self.assertEqual(result["simulated_order"], ["103", "4", "13"])
        self.assertEqual(result["result"], "complete")
        sparse = self.request(periods=["07", "DJF"])
        self.assertEqual(sparse["array"], "103,13%1")

    def test_no_start_or_missing_accounting(self):
        sim = self.started()
        queue, _ = sim.sample()
        self.assertEqual(sim.advance(queue, ""), "withheld")
        sim.checkpoints["103"], sim.outputs["103"] = sim.record("103")
        _, success = sim.sample()
        for observation in ("", success.replace("COMPLETED", "RUNNING")):
            self.assertEqual(sim.advance(queue, observation), "withheld")
            self.assertEqual(sim.trace, ["103"])
        self.assertEqual(sim.advance(queue, success), "simulated release")
        self.assertEqual(sim.trace, ["103", "4"])

    def test_pending_conflict_cannot_be_cleared_by_clean_terminal_history(self):
        for job, node in (("999", "hpc-01"), ("903", "hpc-18")):
            with self.subTest(job=job, node=node):
                sim = self.returned()
                row = f"700_103|{job}|PENDING|0:0|fixture|{node}|0|paper-simulation|fixture"
                self.stop(sim, sim.sample()[0], row)

    def test_terminal_before_guard_and_failure_before_start(self):
        for status in ("COMPLETED|0:0", "FAILED|1:0", "CANCELLED|0:0"):
            sim = self.started()
            self.stop(sim, sim.sample()[0], f"700_103|903|{status}|fixture|hpc-01|0|paper-simulation|fixture")

    def test_missing_hold_and_conflicting_evidence(self):
        for case in ("unheld", "missing", "active", "duplicate", "failed", "restart", "wrong_node", "wrong_job"):
            with self.subTest(case=case):
                sim = self.returned()
                queue, row = sim.sample()
                variants = {
                    "unheld": (queue.replace("JobHeldUser", "Resources"), row),
                    "missing": ("", row),
                    "active": (queue + "\n700|103|RUNNING|None|hpc-01|paper-simulation|fixture", row),
                    "duplicate": (queue, row + "\n" + row),
                    "failed": (queue, row.replace("0:0", "1:0")),
                    "restart": (queue, row.replace("|0|paper", "|1|paper")),
                    "wrong_node": (queue, row.replace("hpc-01", "hpc-13")),
                    "wrong_job": (queue, row.replace("|903|", "|999|")),
                }
                self.stop(sim, *variants[case])

    def test_damaged_execution_or_output(self):
        for key, value in (("start", {"index": "4"}), ("preflight", {"status": "failed"}),
                           ("preflight", {"receipt": "stale"}), ("guard", {"active_claim": True}),
                           ("claim", {"job": "123"}), ("receipt", {"qc": "failed"}),
                           ("guard", {"receipt": "unlinked"}), ("guard", {"returned": False})):
            sim = self.returned()
            sim.checkpoints["103"][key].update(value)
            self.stop(sim, *sim.sample())
        sim = self.returned()
        sim.outputs["103"] = b"x" * len(sim.outputs["103"])
        self.stop(sim, *sim.sample())

    def test_affinity_includes_incompatible_core(self):
        sim = self.returned()
        preflight = sim.checkpoints["103"]["preflight"]
        preflight["cpus"].append(1)
        preflight["cpuinfo"] += "\n\nprocessor: 1\nflags: sse sse2"
        with self.assertRaisesRegex(ValueError, "Incompatible assigned CPU"):
            sim.advance(*sim.sample())
        self.assertEqual(sim.trace, ["103"])

    def test_previous_success_must_remain_verified(self):
        for case in ("accounting", "output", "history", "plan"):
            sim = self.returned()
            sim.advance(*sim.sample())
            sim.checkpoints["4"], sim.outputs["4"] = sim.record("4")
            queue, history = sim.sample()
            if case == "accounting":
                history = history.splitlines()[-1]
            elif case == "output":
                sim.outputs["103"] = b"stale"
            elif case == "history":
                sim.state["groups"].reverse()
            else:
                sim.plan["window"] = "2090-2100"
            self.stop(sim, queue, history)

    def test_other_attempt_and_changed_worker_block(self):
        sim = self.returned()
        other = self.returned()
        sim.checkpoints = deepcopy(other.checkpoints)
        sim.outputs = deepcopy(other.outputs)
        self.stop(sim, *sim.sample())
        sim = self.returned()
        with patch.object(paper, "worker_digest", return_value="changed"):
            self.stop(sim, *sim.sample())

    def test_no_reissue_after_completion_or_lost_confirmation(self):
        sim = paper.Simulation(self.local, self.request(periods=["whole"]))
        sim.advance(*sim.sample())
        sim.checkpoints["4"], sim.outputs["4"] = sim.record("4")
        self.assertEqual(sim.advance(*sim.sample()), "complete")
        with self.assertRaisesRegex(ValueError, "Stopped"):
            sim.advance(*sim.sample())
        self.assertEqual(sim.trace, ["4"])

        sim = self.returned()
        sim.advance(*sim.sample())
        sim.state["done"]["103"]["job"] = "902"
        queue, history = sim.sample()
        self.stop(sim, queue, history.replace("|903|", "|902|"))


if __name__ == "__main__":
    unittest.main()
