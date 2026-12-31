#!/usr/bin/env python3
# ==============================================================================
#  Check the offline oxygen writer and verifier handoff
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Local synthetic evidence only.
#
#  python3 -IB scripts/tools/test_oxygen_sequential_diagnostic.py -v
#  Test independent process exits, scheduler fixtures and private marker
#  integrity. Temporary files are removed on exit. No site commands.
# ==============================================================================

"""Focused checks for the two successive single-node roles."""

from contextlib import redirect_stdout
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oxygen_sequential_diagnostic as seq


# ==============================================================================
#  1. Require positive closure before creating a second process
# ==============================================================================

class Sequential(unittest.TestCase):
    def setUp(self):
        context = seq.disposable()
        self.run = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.a, self.b = seq.Job("A", "101"), seq.Job("B", "102")
        self.record = self.run.roots[0] / "writer.json"
        self.log = io.StringIO()
        output = redirect_stdout(self.log)
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def prepare(self):
        digest = seq.write(self.run, self.a)
        return seq.Outcome(0, (), (self.a.terminal_row(self.run.nonce),), digest)

    def blocked(self, result):
        launch = Mock(return_value=(self.a, result))
        with self.assertRaises((ValueError, FileNotFoundError)):
            seq.sequence(self.run, launch)
        launch.assert_called_once_with(self.run, "A", None)

    def test_actual_separate_processes_and_verified_cleanup(self):
        result = subprocess.run([sys.executable, "-IB", seq.__file__], capture_output=True,
                                text=True, check=True, timeout=75)
        events = [json.loads(line) for line in result.stdout.splitlines()]
        phases = [(e["rank"], e["phase"]) for e in events
                  if e["phase"] in {"local_entry", "finished", "local_exit", "writer_confirmed"}]
        self.assertEqual(phases, [("A", "local_entry"), ("A", "finished"), ("driver", "local_exit"),
                                  ("driver", "writer_confirmed"), ("B", "local_entry"),
                                  ("B", "finished"), ("driver", "local_exit")])
        entries = [e for e in events if e["phase"] == "local_entry"]
        self.assertEqual([e["simulated_node"] for e in entries], ["hpc-01", "hpc-18"])
        self.assertEqual(len({e["pid"] for e in entries}), 2)
        self.assertEqual(len({e["writer_sha256"] for e in events if "writer_sha256" in e}), 1)
        for rank in "AB":
            reads = [e for e in events if e["rank"] == rank and e["phase"] == "read_verified"]
            self.assertEqual([e["store"] for e in reads], list(seq.probe.STORES))
            for read in reads:
                self.assertEqual(read["expected_sha256"], read["actual_sha256"])
                self.assertEqual(read["changed"], {})
                self.assertEqual(len(read["samples"]), 4)
        self.assertEqual(events[-1]["cleanup"], "verified")
        self.assertEqual(events[-1]["hosts"], 1)

    def test_missing_active_duplicate_conflicting_or_failed_even_with_receipt(self):
        ok = self.prepare()
        row, = ok.accounting
        failed = row[:-2] + ("FAILED", "1:0")
        for change in (dict(exit_code=1), dict(active=("101",)), dict(active=None),
                       dict(accounting=()), dict(accounting=(row, row)), dict(accounting=(row, failed)),
                       dict(accounting=(failed,)), dict(accounting=(row[:-1] + ("1:0",),)),
                       dict(accounting=(self.b.terminal_row(self.run.nonce),)),
                       dict(digest=""), dict(digest="0" * 64)):
            with self.subTest(change=change):
                self.blocked(replace(ok, **change))

    def test_interruption_before_receipt_and_no_retry(self):
        launch = Mock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            seq.sequence(self.run, launch)
        launch.assert_called_once()
        self.blocked(seq.Outcome(0, (), (self.a.terminal_row(self.run.nonce),), "a" * 64))

    def test_bad_verifier_evidence_never_finishes_or_retries(self):
        first = self.prepare()
        second = seq.Outcome(0, (), (self.b.terminal_row(self.run.nonce),), first.digest)
        for change in (dict(exit_code=2), dict(accounting=()), dict(digest="a" * 64)):
            launch = Mock(side_effect=[(self.a, first), (self.b, replace(second, **change))])
            with self.assertRaises(ValueError):
                seq.sequence(self.run, launch)
            self.assertEqual(launch.call_count, 2)
            launch.assert_called_with(self.run, "B", (self.a, first))

    def test_reject_swapped_hosts_requeue_arrays_and_two_node_launch(self):
        for job, other in ((self.a, self.b), (self.b, self.a)):
            nonce = self.run.nonce
            env = dict(SLURM_JOB_ID=job.number, SLURM_JOB_NAME=job.name(nonce),
                       SLURM_JOB_NODELIST=job.node, SLURM_JOB_PARTITION="grit_nodes",
                       SLURM_JOB_NUM_NODES="1", SLURM_NTASKS="1", SLURM_CPUS_PER_TASK="1")
            job.check(nonce, env, job.node + ".grit.ucsb.edu")
            for host in (other.node, "hpc-10", job.node + ".other"):
                with self.assertRaises(ValueError):
                    job.check(nonce, env, host)
            for key, value in (("JOB_ID", other.number), ("JOB_NAME", other.name(nonce)),
                               ("JOB_NODELIST", other.node), ("ARRAY_TASK_ID", "0"),
                               ("RESTART_COUNT", "1"), ("NTASKS", "2"), ("JOB_NUM_NODES", "2"),
                               ("CPUS_PER_TASK", "2"), ("JOB_PARTITION", "other")):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    job.check(nonce, {**env, "SLURM_" + key: value}, job.node)

    def test_reused_writer_id_rejected_before_verifier_reads(self):
        first = self.prepare()
        repeated = seq.Job("B", self.a.number)
        with patch.object(seq, "check_record") as read, self.assertRaisesRegex(ValueError, "Wrong verifier"):
            seq.verify(self.run, self.a, repeated, first)
        read.assert_not_called()
        second = replace(first, accounting=(repeated.terminal_row(self.run.nonce),))
        launch = Mock(side_effect=[(self.a, first), (repeated, second)])
        with self.assertRaisesRegex(ValueError, "Wrong verifier"):
            seq.sequence(self.run, launch)

    def test_reject_site_environment_and_supplied_paths(self):
        with patch.object(seq, "disposable") as fixture:
            with self.assertRaises(ValueError):
                seq.main(["/tmp"])
            for name in ("SLURM_JOB_ID", "SBATCH_EXPORT", "OXYGEN_TEST_KIT", "O2_STATE"):
                with patch.dict(os.environ, {name: "fake"}), self.assertRaises(ValueError):
                    seq.main([])
            fixture.assert_not_called()


# ==============================================================================
#  2. Fail closed on stale receipts and stable-looking content changes
# ==============================================================================

    def test_changed_receipt_with_new_digest_or_stale_job(self):
        ok = self.prepare()
        altered = json.loads(self.record.read_bytes())
        altered["writer"] = "999"
        self.record.chmod(0o600)
        self.record.write_bytes(seq.adm.encode(altered))
        self.record.chmod(0o400)
        self.blocked(ok)
        self.blocked(replace(ok, digest=seq.adm.sha(self.record.read_bytes())))

    def test_same_size_preserved_mtime_corruption_on_each_store(self):
        ok = self.prepare()
        for root, store in zip(self.run.roots, seq.probe.STORES):
            path = root / "fixture"
            raw, info = path.read_bytes(), path.stat()
            path.chmod(0o600)
            path.write_bytes(b"x" * len(raw))
            path.chmod(0o400)
            os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
            with self.subTest(store=store), self.assertRaisesRegex(ValueError, "wrong content"):
                seq.verify(self.run, self.a, self.b, ok)
            failure = json.loads(self.log.getvalue().splitlines()[-1])
            self.assertEqual((failure["store"], failure["changed"]), (store, {}))
            self.assertNotEqual(failure["actual_sha256"], failure["expected_sha256"])
            path.chmod(0o600)
            path.write_bytes(raw)
            path.chmod(0o400)

    def test_unchanged_bytes_in_replacement_file(self):
        ok = self.prepare()
        path = self.run.roots[2] / "fixture"
        path.rename(path.with_name("moved"))
        seq.adm.create(path, path.with_name("moved").read_bytes(), 0o400)
        self.blocked(ok)

    def test_verifier_rechecks_closure_and_pinned_reader(self):
        ok = self.prepare()
        with patch.object(seq.probe.Run, "validate", side_effect=ValueError("pinned rejection")) as check:
            with self.assertRaisesRegex(ValueError, "Unresolved"):
                seq.verify(self.run, self.a, self.b, replace(ok, active=("101",)))
            check.assert_not_called()
            with self.assertRaisesRegex(ValueError, "pinned rejection"):
                seq.verify(self.run, self.a, self.b, ok)
            check.assert_called_once()

    def test_writer_cannot_overwrite_or_finish_after_failed_validation(self):
        with patch.object(seq.probe.Run, "validate", side_effect=ValueError), self.assertRaises(ValueError):
            self.prepare()
        self.assertFalse(self.record.exists())
        with self.assertRaises(FileExistsError):
            self.prepare()
        self.assertFalse(self.record.exists())


if __name__ == "__main__":
    unittest.main()
