#!/usr/bin/env python3
# ==============================================================================
#  Check local isolation, accounting observations and the oxygen preservation map
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Passing includes reproducing unsafe admissions.
#
#  python3 -IB scripts/tools/test_oxygen_validation.py -v
#  Use the two local input variables documented in docs/oxygen_validation.md.
#  Only disposable state is written. No scheduler, research data or installation.
# ==============================================================================

"""Characterize the pinned controller. The separate assessment reports safety failures."""

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oxygen_validation as validation


# ==============================================================================
#  1. Reject operational inputs and verify the synthetic execution boundary
# ==============================================================================

class Offline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        validation.offline_only([])
        cls.verified = validation.baseline()

    def replay(self):
        context = validation.fixture(self.verified)
        result = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return result


class Isolation(Offline):
    def test_no_operational_controls(self):
        for option in ("--apply", "--submit", "--resume", "--work", "--state", "07", "8"):
            with self.subTest(option=option), self.assertRaisesRegex(ValueError, "No arguments"):
                validation.offline_only([option])
        for key in ("O2_PLAN_SHA256", "SLURM_JOB_ID", "SBATCH_ACCOUNT"):
            with patch.dict(os.environ, {key: "stale"}), self.assertRaisesRegex(ValueError, "inherited"):
                validation.offline_only([])

    def test_no_user_selected_temporary_root(self):
        with patch.dict(os.environ, TMPDIR=str(Path.home())), self.assertRaisesRegex(
                ValueError, "system temporary"):
            validation.local_base()

    def test_no_production_state_or_external_process(self):
        original = Path.home()
        with validation.fixture(self.verified) as run:
            self.assertNotEqual(run.home, original)
            self.assertEqual(Path.home(), run.home)
            self.assertEqual(run.home.stat().st_mode & 0o077, 0)
            self.assertEqual(os.environ["PATH"], "")
            self.assertNotIn("rebuild_publish", sys.modules)
            with self.assertRaisesRegex(AssertionError, "No child"):
                subprocess.run(["forbidden-offline-child"])
            run.controller.c.STATE = original / ".oxygen-rebuild"
            with self.assertRaisesRegex(ValueError, "Unexpected state"):
                run.task(2, validation.RUNNING)
            self.assertFalse(run.markers)
        self.assertFalse(run.home.exists())
        self.assertEqual(Path.home(), original)

    def test_missing_or_redirected_state(self):
        run = self.replay()
        moved = run.home / "moved"
        run.path.rename(moved)
        run.path.symlink_to(moved)
        with self.assertRaisesRegex(ValueError, "Unexpected state"):
            run.task(2, validation.RUNNING)
        self.assertFalse(run.queries)

    def test_no_group_eight_and_no_modified_settings(self):
        run = self.replay()
        with self.assertRaisesRegex(ValueError, "Unexpected diagnostic task"):
            run.task(8, validation.RUNNING)
        run.args.settings.write_text("{}")
        with self.assertRaisesRegex(ValueError, "Changed settings"):
            run.task(2, validation.RUNNING)
        self.assertFalse(run.read()["active"])

    def test_damaged_intent_and_wrong_plan(self):
        run = self.replay()
        saved = json.loads(run.path.read_text())
        saved["record"]["plan"]["token"] = "another-attempt"
        run.path.write_text(json.dumps(saved))
        with self.assertRaisesRegex(ValueError, "Damaged checkpoint"):
            run.task(2, validation.RUNNING)
        run.cp.save(run.path, saved["record"])
        with self.assertRaisesRegex(ValueError, "superseded"):
            run.task(2, validation.RUNNING)
        self.assertFalse(run.queries)

    def test_unassigned_intent_cannot_admit(self):
        run = self.replay()
        pending = dict(run.read(), array=None)
        run.cp.save(run.path, pending)
        with self.assertRaisesRegex(ValueError, "superseded"):
            run.task(2, validation.RUNNING)
        self.assertEqual(run.read(), pending)
        self.assertFalse(run.markers)


# ==============================================================================
#  2. Separate successful detection from a reproducible failure to stop
# ==============================================================================

class Admission(Offline):
    def test_positive_control_and_duplicate_rejection(self):
        run = self.replay()
        run.task(2, validation.RUNNING)
        self.assertEqual(run.markers, [2])
        self.assertEqual(set(run.read()["finished"]), {"2"})
        with self.assertRaisesRegex(ValueError, "Duplicate task"):
            run.task(2, validation.RUNNING)
        self.assertEqual(run.queries, [validation.RUNNING])

    def test_stops_on_visible_failure_even_with_success_row(self):
        run = self.replay()
        with self.assertRaisesRegex(ValueError, "501_152 FAILED"):
            run.task(2, "501_152|COMPLETED|0:0\n" + validation.AFTER_FAILURE)
        self.assertEqual(run.read()["halted"]["index"], 2)
        with self.assertRaisesRegex(ValueError, "Array stopped"):
            run.task(9, "501_9|RUNNING|0:0")
        self.assertFalse(run.markers)

    def test_empty_wrong_array_or_unavailable_accounting(self):
        for response, error in [
            ("", ValueError), ("999_2|RUNNING|0:0", ValueError), ("501_2|", ValueError),
            (subprocess.TimeoutExpired("sacct", 40), subprocess.TimeoutExpired),
            (subprocess.CalledProcessError(1, "sacct"), subprocess.CalledProcessError),
        ]:
            with self.subTest(response=response), validation.fixture(self.verified) as run:
                with self.assertRaises(error):
                    run.task(2, response)
                self.assertEqual(run.queries, [response])
                self.assertEqual(run.read()["halted"], dict(index=2, job="602"))
                self.assertFalse(run.markers)

    def test_terminal_and_nonzero_failures(self):
        for failure in ("TIMEOUT|0:0", "CANCELLED|0:15", "NODE_FAIL|0:0",
                        "OUT_OF_MEMORY|0:9", "COMPLETED|1:0", "COMPLETED|0:9"):
            with self.subTest(failure=failure), validation.fixture(self.verified) as run:
                with self.assertRaisesRegex(ValueError, "Review array task"):
                    run.task(2, validation.RUNNING + "\n501_152|" + failure)
                self.assertFalse(run.markers)

    def test_preflight_failure_has_no_local_trace_and_allows_handoff(self):
        run = self.replay()
        before = run.read()
        with self.assertRaisesRegex(ValueError, "Unverified Slurm allocation"):
            run.preflight_failure()
        self.assertEqual(run.read(), before)
        run.task(2, validation.RUNNING)
        self.assertEqual(run.markers, [2], "Reassess the documented preclaim blocker")

    def test_interruption_before_durable_claim_allows_handoff(self):
        run = self.replay()
        before = run.read()
        with patch.object(run.cp, "save", side_effect=InterruptedError), self.assertRaises(
                InterruptedError):
            run.task(152, "501_152|RUNNING|0:0")
        self.assertEqual(run.read(), before)
        self.assertFalse(run.queries)
        run.task(2, validation.RUNNING)
        self.assertEqual(run.markers, [2], "Reassess the documented lost-claim blocker")

    def test_duplicate_stale_and_delayed_rows_reproduce_blockers(self):
        for result in validation.assess(self.verified):
            with self.subTest(case=result["case"]):
                visible = result["case"] == "visible_failure"
                self.assertEqual(result["admitted"], [] if visible else [2])
                self.assertEqual(result["halted_before_update"] is not None, visible)
                self.assertEqual(result["halted_at_end"]["index"], 2 if visible else 9)

    def test_interruption_after_claim_preserves_evidence(self):
        run = self.replay()
        save = run.cp.save

        # Break immediately after the durable claim, before the controller's
        # exception handler. Unwinding releases the process lock.

        def interrupted(path, record):
            save(path, record)
            raise InterruptedError("claim persisted")

        with patch.object(run.cp, "save", interrupted), self.assertRaises(InterruptedError):
            run.task(152, "501_152|RUNNING|0:0")
        self.assertEqual(run.read()["active"], {"152": "752"})
        self.assertIsNone(run.read()["halted"])
        with self.assertRaisesRegex(RuntimeError, "Interrupted group 152"):
            run.task(2, validation.RUNNING)
        self.assertEqual(run.read()["active"]["152"], "752")
        self.assertEqual(run.read()["halted"]["index"], 2)
        self.assertFalse(run.queries)
        self.assertFalse(run.markers)


# ==============================================================================
#  3. Check the preservation scope without reading or copying any product
# ==============================================================================

class Catalogue(Offline):
    def test_pinned_global_coverage_references(self):
        expected = {"0p05": (710204262, 35204, 33310), "0p25": (28412661, 1313, 1336)}
        for grid, totals in expected.items():
            rows = self.verified.coverage[grid]
            self.assertEqual(len(rows), 50)
            self.assertEqual(len({row["depth_m"] for row in rows}), 50)
            for row in rows:
                self.assertEqual(row["resolution"], grid)
                counts = [int(row[f"n{i}"]) for i in range(6)]
                self.assertEqual(sum(counts), int(row["wet"]))
                self.assertEqual(sum((5 - n) * count for n, count in enumerate(counts)),
                                 int(row["excluded"]))
                self.assertEqual(sum(int(row[m]) for m in self.verified.products.MODELS),
                                 sum(n * count for n, count in enumerate(counts)))
            self.assertEqual(tuple(sum(int(row[k]) for row in rows)
                                   for k in ("wet", "n0", "n1")), totals)

    def test_all_relative_paths_and_original_absence_keys(self):
        rows = validation.catalogue(self.verified)
        self.assertEqual(self.verified.cp.digest(rows),
                         "dad1a1ab2224da91b42ac22ddeb50810884b9b127649bac0017489b1c0e5f545")
        reference = {key for index, key, name in rows if index == 8}
        absent = {"0p05/model_count", "0p05/wet", "0p25/model_mean", "0p25/model_sd",
                  "0p25/model_count", "0p25/wet"}
        self.assertEqual(len(reference - absent), 32)
        self.assertEqual(len(reference & absent), 6)

    def test_duplicate_cross_group_mapping_rejected(self):
        products = self.verified.products
        fixed = products.targets(Path("catalogue"), products.GROUPS[8])
        with patch.object(products, "targets", return_value=fixed), self.assertRaisesRegex(
                ValueError, "Duplicate or missing"):
            validation.catalogue(self.verified)


if __name__ == "__main__":
    unittest.main()
