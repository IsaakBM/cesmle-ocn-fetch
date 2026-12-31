#!/usr/bin/env python3
# ==============================================================================
#  Check marker evidence and peer startup failure boundaries
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Only local synthetic fixtures are used.
#
#  python3 -IB scripts/tools/test_oxygen_startup_diagnostic.py -v
#  Exercise complete reads, isolated metadata faults and late or absent peers.
#  The temporary roots are removed on exit. No scheduler access.
# ==============================================================================

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oxygen_startup_diagnostic as diagnostic

probe = diagnostic.harness()


# ==============================================================================
#  1. Distinguish the descriptor, pathname and exact digest on one read
# ==============================================================================

class Startup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        probe.offline_only([])

    def setUp(self):
        context = probe.disposable()
        self.run = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.root = self.run.roots[2]
        self.path = self.root / "fixture"
        self.expected = probe.rec.digest([self.run.nonce, "sb5-tmp"])
        self.trace = io.StringIO()

    def events(self):
        return [json.loads(line) for line in self.trace.getvalue().splitlines()]

    def reject(self):
        with redirect_stdout(self.trace), self.assertRaises(ValueError):
            diagnostic.observe_marker("A", "sb5-tmp", self.root, self.expected)
        start, failure = self.events()
        self.assertEqual(start["phase"], "read_start")
        self.assertEqual(failure["phase"], "read_failed")
        self.assertEqual(failure["store"], "sb5-tmp")
        return failure

    def test_each_guarded_descriptor_field(self):
        original = self.path.stat()
        before = diagnostic.attributes(original)
        for field in ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns"):
            self.trace = io.StringIO()
            changed = SimpleNamespace(**{**before, field: before[field] + 1})
            with self.subTest(field=field), patch.object(os, "fstat", side_effect=[original, changed]) as calls:
                failure = self.reject()
                self.assertEqual(calls.call_count, 2)
                self.assertEqual(failure["changed"], {"fd_after": {field: [before[field], before[field] + 1]}})
                self.assertEqual(failure["actual_sha256"], self.expected)
                self.assertEqual(failure["samples"]["path_after"], before)

    def test_path_after_differs_in_multiple_fields(self):
        original = Path.lstat
        baseline = diagnostic.attributes(self.path.stat())
        altered = {"st_size": 51, "st_mtime_ns": 123, "st_ctime_ns": 456}
        count = 0

        def snapshot(path):
            nonlocal count
            if path == self.path:
                count += 1
                if count == 2:
                    return SimpleNamespace(**{**baseline, **altered})
            return original(path)

        with patch.object(Path, "lstat", snapshot):
            failure = self.reject()
        self.assertEqual(failure["changed"], {"path_after": {k: [baseline[k], v] for k, v in altered.items()}})
        self.assertEqual(failure["actual_sha256"], self.expected)
        self.assertEqual(count, 2)

    def test_replaced_before_open_stops_before_content(self):
        attrs = diagnostic.attributes(self.path.stat())
        attrs["st_ino"] += 1
        with patch.object(os, "fstat", return_value=SimpleNamespace(**attrs)):
            failure = self.reject()
        self.assertIsNone(failure["actual_sha256"])
        self.assertEqual(failure["operation"], "fd_open")
        self.assertEqual(set(failure["changed"]["fd_open"]), {"st_ino"})

    def test_equal_size_rewrite_with_preserved_mtime(self):
        info = self.path.stat()
        self.path.chmod(0o600)
        self.path.write_bytes(b"x" * info.st_size)
        self.path.chmod(0o400)
        os.utime(self.path, ns=(info.st_atime_ns, info.st_mtime_ns))
        failure = self.reject()
        self.assertEqual(failure["changed"], {})
        self.assertEqual(failure["samples"]["path_before"]["st_mtime_ns"], info.st_mtime_ns)
        self.assertEqual(failure["actual_sha256"], probe.adm.sha(b"x" * info.st_size))
        self.assertNotEqual(failure["actual_sha256"], self.expected)

    def test_redirected_marker_fails_before_open(self):
        self.path.unlink()
        self.path.symlink_to(self.run.roots[0] / "fixture")
        with patch.object(os, "open", side_effect=AssertionError("Unexpected open")):
            failure = self.reject()
        self.assertIsNone(failure["actual_sha256"])


# ==============================================================================
#  2. Keep preflight separate from peer waiting and terminate on uncertainty
# ==============================================================================

    def test_mismatch_stops_before_exchange_without_retry(self):
        self.path.chmod(0o600)
        self.path.write_bytes(b"x" * self.path.stat().st_size)
        with redirect_stdout(self.trace), patch.object(probe.Run, "signal") as signal, \
                patch.object(probe.Run, "wait") as wait, self.assertRaises(ValueError):
            diagnostic.local_peer(self.run.nonce, self.run.roots, "A")
        events = self.events()
        self.assertEqual(events[0]["phase"], "entered")
        self.assertEqual(events[-1]["operation"], "markers")
        self.assertEqual([e["phase"] for e in events if e.get("store") == "sb5-tmp"],
                         ["root_check", "read_start", "read_failed"])
        signal.assert_not_called()
        wait.assert_not_called()

    def test_original_validation_still_blocks(self):
        with redirect_stdout(self.trace), patch.object(probe.Run, "validate", side_effect=ValueError), \
                patch.object(probe.Run, "signal") as signal, self.assertRaises(ValueError):
            diagnostic.local_peer(self.run.nonce, self.run.roots, "B")
        signal.assert_not_called()
        self.assertEqual(self.events()[-1]["operation"], "pinned_validation")

    def test_pinned_reader_only_failure_uses_exact_original_operands(self):
        original = self.path.stat()
        values = diagnostic.attributes(original)
        changed = SimpleNamespace(**{**values, "st_ctime_ns": original.st_ctime_ns + 1})
        samples = [info for root in self.run.roots for info in [(root / "fixture").stat()] * 2]
        samples[-1] = changed
        with patch.object(os, "fstat", side_effect=samples) as calls, redirect_stdout(self.trace), \
                self.assertRaisesRegex(ValueError, "Changed while reading"):
            diagnostic.pinned_validation(probe, self.run, "A")
        self.assertEqual(calls.call_count, 6)
        failure, = self.events()
        self.assertEqual(failure["store"], "sb5-tmp")
        self.assertEqual(failure["changed"], {"st_ctime_ns": [original.st_ctime_ns, changed.st_ctime_ns]})
        self.assertEqual(failure["actual_sha256"], self.expected)
        self.assertNotIn(self.run.nonce, self.trace.getvalue())

    def test_late_observation_cannot_pass(self):
        clock = Mock(return_value=0)

        def delayed(*args, **kwargs):
            self.assertEqual(kwargs["timeout"], 12)
            clock.return_value = 12_000_000_001
            return "B"

        with patch.object(diagnostic.time, "monotonic_ns", clock), patch.object(probe.Run, "wait", delayed), \
                redirect_stdout(self.trace), self.assertRaises(TimeoutError):
            diagnostic.local_peer(self.run.nonce, self.run.roots, "A")
        self.assertEqual(self.events()[-1]["operation"], "exchange")

    def test_rank_failure_stops_waiting_sibling(self):
        a = Mock(sentinel=11, exitcode=1)
        b = Mock(sentinel=12)
        a.is_alive.return_value = False
        b.is_alive.return_value = True
        with patch.object(diagnostic, "wait", return_value=[11]) as wait, \
                patch.object(diagnostic, "event"), self.assertRaises(RuntimeError):
            diagnostic.supervise([a, b])
        wait.assert_called_once()
        b.kill.assert_called_once()
        b.join.assert_called_once()

    def test_two_independent_local_ranks(self):
        result = subprocess.run([sys.executable, "-IB", diagnostic.__file__], check=True,
                                capture_output=True, text=True, timeout=40)
        observed = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(observed[-1]["cleanup"], "verified")
        for rank in ("A", "B"):
            events = [e for e in observed if e["rank"] == rank]
            self.assertEqual(events[0]["phase"], "entered")
            self.assertEqual(events[-1]["phase"], "exchange_verified")
            self.assertEqual([e["elapsed_ns"] for e in events], sorted(e["elapsed_ns"] for e in events))
            verified = [e for e in events if e["phase"] == "read_verified"]
            self.assertEqual([e["store"] for e in verified], list(probe.STORES))
            for event in verified:
                self.assertEqual(set(event["samples"]), {"path_before", "fd_open", "fd_after", "path_after"})
                self.assertEqual(event["changed"], {})
                self.assertEqual(event["expected_sha256"], event["actual_sha256"])


if __name__ == "__main__":
    unittest.main()
