#!/usr/bin/env python3
# ==============================================================================
#  Verify the two-peer diagnostic and its failure reporting
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. No scheduler, worker or real state required.
#
#  python3 -IB scripts/tools/test_oxygen_cross_node.py -v
#  Use local disposable fixtures only. Report the result to the terminal.
# ==============================================================================

"""Stop on broken isolation, lost updates or an invalid approval."""

from contextlib import nullcontext
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oxygen_cross_node as probe
from oxygen_cross_node import adm


# ==============================================================================
#  1. Check the local driver, independent clients and bounded barriers
# ==============================================================================

class Diagnostic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        probe.offline_only([])

    def test_two_process_rehearsal(self):
        before = Path.home()
        report = probe.rehearse()
        self.assertEqual(Path.home(), before)
        self.assertEqual(report["hosts"], 1)
        self.assertEqual(report["peers"], 2)
        self.assertEqual(report["locks_per_direction"], 6)
        self.assertEqual(report["equal_size_rewrites"], 3)
        self.assertEqual(report["reservations"], 1)
        self.assertEqual(report["interrupted_replays"], 0)
        self.assertEqual(report["completed"], [152])
        self.assertEqual(report["outstanding"], [2])
        self.assertEqual(report["withheld"], [9])
        self.assertEqual(report["cleanup"], "verified")

    def test_no_site_or_path_inputs(self):
        with self.assertRaises(ValueError):
            probe.offline_only(["--home", "/"])
        with patch.dict(os.environ, SLURM_JOB_ID="1"), self.assertRaises(ValueError):
            probe.rehearse()
        with probe.disposable() as run:
            (run.roots[0] / "race").symlink_to(run.roots[1])
            with self.assertRaises(ValueError), run.home("race"):
                self.fail("Accepted redirected fixture")
        self.assertFalse(any(root.exists() for root in run.roots))

    def test_missing_stale_and_duplicate_signals(self):
        with probe.disposable() as run:
            with self.assertRaises(TimeoutError):
                run.wait("missing", timeout=0)
            adm.replace_record(run.roots[0] / "old.json", ["old-run", "old", True])
            with self.assertRaisesRegex(ValueError, "Stale"):
                run.wait("old")
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                run.signal("old")
            run.signal("abort")
            with self.assertRaisesRegex(RuntimeError, "Peer stopped"):
                run.wait("missing")

    def test_noop_lock_cannot_pass(self):
        with probe.disposable() as run, patch.object(probe.rec, "locked_file", return_value=nullcontext()):
            with self.assertRaisesRegex(AssertionError, "Simultaneous lock ownership"):
                probe.require_exclusion(run.roots[0])


# ==============================================================================
#  2. Alter only disposable evidence before the second client reads it
# ==============================================================================

    def test_changed_decision_and_changed_closure(self):
        with probe.disposable() as run:
            (run.roots[0] / "race").mkdir(mode=0o700)
            with run.home("race") as home:
                pin = probe.prepare(home)
                path = home / "synthetic-approval"
                original = adm.read(path, pin)
                path.chmod(0o600)
                path.write_bytes(original.replace(b"synthetic-only", b"synthetic-evil"))
                path.chmod(0o400)
                with self.assertRaisesRegex(ValueError, "Content mismatch"):
                    probe.reserve(home, pin)
                path.chmod(0o600)
                path.write_bytes(original)
                path.chmod(0o400)
                current = home / adm.STATE / "remaining/current.json"
                previous = adm.receipt(current)
                previous["plan"]["token"] = "f" * 32
                current.write_bytes(probe.envelope(previous))
                with self.assertRaisesRegex(ValueError, "exact closure"):
                    probe.reserve(home, pin)
                self.assertEqual([p.name for p in adm.registry().iterdir()], ["owner.lock"])

    def test_torn_tip_cannot_resume(self):
        with probe.disposable() as run:
            (run.roots[0] / "monitor").mkdir(mode=0o700)
            probe.expect_stop(probe.monitor, run)
            with run.home("monitor") as home:
                name, _ = run.wait("return-tip")
                (adm.registry() / name / "tip.json").write_bytes(b"[")
            with self.assertRaisesRegex(ValueError, "Incomplete admission history"):
                probe.resume(run)
            self.assertFalse((home / "marker-2").exists())

    def test_same_size_modified_preflight_blocks_next_marker(self):
        with probe.disposable() as run:
            (run.roots[0] / "monitor").mkdir(mode=0o700)
            probe.expect_stop(probe.monitor, run)
            with run.home("monitor") as home:
                name, _ = run.wait("return-tip")
                path = adm.registry() / name / "slurm-752-synthetic/preflight.json"
                before = path.stat()
                raw = adm.read(path)
                self.assertEqual(json.loads(raw)["status"], "passed")
                path.write_bytes(raw.replace(b"passed", b"failed"))
                os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
                self.assertEqual(before.st_size, path.stat().st_size)
                self.assertEqual(before.st_mtime_ns, path.stat().st_mtime_ns)
            with self.assertRaisesRegex(ValueError, "preflight"):
                probe.resume(run)
            self.assertFalse((home / "marker-2").exists())


if __name__ == "__main__":
    unittest.main()
