#!/usr/bin/env python3
# ==============================================================================
#  Check the sequential SB5 observation boundary with local synthetic evidence
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. No scheduler or real storage clients.
#
#  python3 -IB scripts/tools/test_oxygen_sequential_visibility.py -v
#  Create only temporary private fixtures. Simulate elapsed time, site ACLs
#  and accounting. The unchanged writer, readers and verifier run locally.
# ==============================================================================

"""Only initially absent SB5 names are eligible for a bounded wait."""

from contextlib import redirect_stdout, redirect_stderr
from dataclasses import replace
import errno
import io
import json
import os
from pathlib import Path
import stat
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oxygen_sequential_diagnostic as seq
import oxygen_sequential_visibility as visibility


# ==============================================================================
#  1. Simulate three separate private parents and independent scheduler results
# ==============================================================================

class Site:
    def __init__(self, original):
        self.TOKEN = original.nonce
        self.BASES = tuple(p.parent / store for p, store in zip(original.roots, seq.probe.STORES))
        for parent in self.BASES:
            parent.mkdir(mode=0o700)
        self.IDS = [p.lstat().st_ino for p in self.BASES]
        roots = tuple(parent / p.name for parent, p in zip(self.BASES, original.roots))
        self.run = seq.probe.Run(self.TOKEN, roots)
        self.nfs_private = Mock()
        self.roots_ok = Mock(side_effect=self.check_roots)
        self.writer = seq.Job("A", "101")
        digest = seq.write(self.run, self.writer)
        self.result = seq.Outcome(0, (), (self.writer.terminal_row(self.TOKEN),), digest)
        self.closure = Mock(return_value=self.result)

    def checked_directory(self, path):
        seq.adm.private(path)
        info = path.lstat()
        seq.require(stat.S_IMODE(info.st_mode) == 0o700, "Unsafe directory")
        return info.st_ino

    def bind(self):
        seq.require([self.checked_directory(p) for p in self.BASES] == self.IDS, "Changed base")
        self.nfs_private(self.BASES[0])
        self.nfs_private(self.BASES[2])
        return seq, self.run

    def check_roots(self, run):
        for i, path in enumerate(run.roots):
            self.checked_directory(path)
            if i != 1:
                self.nfs_private(path)
            expected = {"fixture", "writer.json"} if i == 0 else {"fixture"}
            seq.require({p.name for p in path.iterdir()} == expected, "Unexpected fixture files")


class Visibility(unittest.TestCase):
    def setUp(self):
        self.log = io.StringIO()
        for context in (redirect_stdout(io.StringIO()), redirect_stderr(self.log)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        context = seq.disposable()
        self.site = Site(context.__enter__())
        self.addCleanup(context.__exit__, None, None, None)
        self.home, self.scratch, self.sb5 = self.site.run.roots
        self.marker = self.sb5 / "fixture"
        self.receipt = self.home / "writer.json"
        self.clock = Mock()
        self.now = 0
        self.clock.monotonic_ns.side_effect = lambda: self.now
        self.clock.time_ns.return_value = 1
        self.clock.sleep.side_effect = self.advance
        self.sleep = self.clock.sleep
        clock = patch.object(visibility, "time", self.clock)
        clock.start()
        self.addCleanup(clock.stop)

    def advance(self, seconds):
        self.now += round(seconds * 1e9)

    def hide(self, path):
        # Create real ENOENT on this local directory entry without deleting it.
        hidden = self.home.parent.parent / ("delayed-" + path.name)
        path.rename(hidden)
        return lambda: hidden.rename(path)

    def confirm(self):
        return visibility.confirm_writer(self.site, "101")

    def refusal(self, error=ValueError):
        with self.assertRaises(error):
            self.confirm()
        self.sleep.assert_not_called()

    def check_handoff(self):
        record = json.loads(json.dumps(self.confirm()))
        outcome = seq.Outcome(record["exit"], tuple(record["active"]),
                              tuple(tuple(row) for row in record["rows"]), record["digest"])
        self.assertEqual(seq.verify(self.site.run, self.site.writer, seq.Job("B", "102"), outcome),
                         self.site.result.digest)
        self.assertEqual(self.site.closure.call_count, 2)
        self.site.roots_ok.assert_called_once_with(self.site.run)

    def test_immediate_visibility(self):
        self.check_handoff()
        self.sleep.assert_not_called()

    def test_directory_then_marker_delayed(self):
        reveal_marker = self.hide(self.marker)
        reveal_root = self.hide(self.sb5)
        actions = iter((reveal_root, reveal_marker))

        def tick(seconds):
            self.advance(seconds)
            next(actions)()

        self.sleep.side_effect = tick
        self.check_handoff()
        events = [json.loads(line) for line in self.log.getvalue().splitlines()]
        self.assertEqual([item["phase"] for item in events], ["sb5_absent", "sb5_visible"] * 2)
        self.assertEqual([item["elapsed_ns"] for item in events], [0, 250000000, 250000000, 750000000])

    def test_directory_and_marker_share_one_budget(self):
        self.hide(self.marker)
        reveal = self.hide(self.sb5)

        def tick(seconds):
            self.advance(seconds)
            if self.now >= 58_000_000_000 and not self.sb5.exists():
                reveal()

        self.sleep.side_effect = tick
        with self.assertRaises(TimeoutError):
            self.confirm()
        self.assertTrue(self.sb5.exists())
        self.assertEqual(self.now, 60_000_000_000)
        self.assertLessEqual(max(call.args[0] for call in self.sleep.call_args_list), 2)
        self.site.roots_ok.assert_not_called()

    def test_never_visible(self):
        self.hide(self.sb5)
        with self.assertRaises(TimeoutError):
            self.confirm()
        self.assertEqual(self.now, 60_000_000_000)
        self.site.closure.assert_called_once()

    def test_late_positive_lookup_is_rejected(self):
        original = visibility.lookup

        def late(fd, name):
            info = original(fd, name)
            self.now = 60_000_000_000
            return info

        with patch.object(visibility, "lookup", late):
            self.refusal(TimeoutError)


# ==============================================================================
#  2. Reject unrelated absence, contradictory evidence and changes after success
# ==============================================================================

    def test_uncertain_accounting_never_reaches_observation(self):
        self.hide(self.sb5)
        ok = self.site.result
        with patch.object(visibility, "observe") as observe:
            for changes in (dict(exit_code=1), dict(active=("101",)), dict(accounting=()),
                            dict(accounting=ok.accounting * 2), dict(digest="0" * 64)):
                self.site.closure.return_value = replace(ok, **changes)
                self.refusal()
            observe.assert_not_called()

    def test_wrong_writer_even_with_matching_digest(self):
        self.hide(self.sb5)
        record = json.loads(self.receipt.read_bytes())
        record["writer"] = "102"
        raw = seq.adm.encode(record)
        self.receipt.chmod(0o600)
        self.receipt.write_bytes(raw)
        self.receipt.chmod(0o400)
        self.site.closure.return_value = replace(self.site.result, digest=seq.adm.sha(raw))
        self.refusal()

    def test_missing_receipt_or_other_store_has_no_grace_period(self):
        self.hide(self.sb5)
        for path in (self.receipt, self.scratch, self.home):
            restore = self.hide(path)
            self.refusal(FileNotFoundError)
            restore()

    def test_missing_parent_or_bad_acl(self):
        self.hide(self.sb5)
        restore = self.hide(self.sb5.parent)
        self.refusal(FileNotFoundError)
        restore()
        self.site.nfs_private.side_effect = PermissionError
        self.refusal(PermissionError)

    def test_errors_and_contradictory_listing(self):
        for code in (errno.EIO, errno.ESTALE, errno.EACCES, errno.ETIMEDOUT):
            with patch.object(visibility, "lookup", side_effect=OSError(code, "stop")):
                self.refusal(OSError)
        with patch.object(visibility, "lookup", side_effect=FileNotFoundError(errno.ENOENT, "absent")):
            self.refusal()

    def test_unexpected_object_or_symlink(self):
        self.hide(self.sb5)
        self.sb5.symlink_to(self.home, target_is_directory=True)
        self.refusal()

    def test_permissions_or_unexpected_sibling(self):
        self.marker.chmod(0o600)
        self.refusal()
        self.marker.chmod(0o400)
        self.hide(self.marker)
        seq.adm.create(self.sb5 / "unexpected", b"wrong")
        self.refusal()

    def test_parent_missing_after_open_is_never_treated_as_child_delay(self):
        with patch.object(visibility.os, "open", side_effect=FileNotFoundError(errno.ENOENT, "parent")):
            self.refusal(FileNotFoundError)

    def test_parent_replaced_while_waiting(self):
        self.hide(self.sb5)

        def replace_parent(seconds):
            self.advance(seconds)
            self.hide(self.sb5.parent)
            self.sb5.parent.mkdir(mode=0o700)

        self.sleep.side_effect = replace_parent
        with self.assertRaises(ValueError):
            self.confirm()
        self.sleep.assert_called_once()

    def test_previously_visible_directory_disappears(self):
        self.hide(self.marker)
        self.sleep.side_effect = lambda seconds: self.hide(self.sb5)
        with self.assertRaises(FileNotFoundError):
            self.confirm()
        self.sleep.assert_called_once()

    def test_replaced_marker_same_bytes(self):
        raw = self.marker.read_bytes()
        self.hide(self.marker)
        seq.adm.create(self.marker, raw, 0o400)
        self.refusal()

    def test_late_appearance_with_same_size_restored_mtime_corruption(self):
        info = self.marker.stat()
        self.marker.chmod(0o600)
        self.marker.write_bytes(b"x" * info.st_size)
        self.marker.chmod(0o400)
        os.utime(self.marker, ns=(info.st_atime_ns, info.st_mtime_ns))
        reveal = self.hide(self.sb5)
        self.sleep.side_effect = lambda seconds: reveal()
        with self.assertRaisesRegex(ValueError, "Content mismatch"):
            self.confirm()
        self.sleep.assert_called_once()

    def test_closure_changes_after_visibility(self):
        ok = self.site.result
        self.site.closure.side_effect = [ok, replace(ok, active=("101",))]
        self.refusal()

    def test_rebind_failure_blocks_handoff(self):
        with patch.object(self.site, "bind", side_effect=[(seq, self.site.run), RuntimeError("mount")]):
            self.refusal(RuntimeError)
        self.site.closure.assert_called_once()

    def test_visible_marker_lost_during_final_confirmation(self):
        def closure(*args):
            if self.site.closure.call_count == 2:
                self.hide(self.marker)
            return self.site.result

        self.site.closure.side_effect = closure
        self.refusal()

    def test_receipt_changes_after_visibility(self):
        def closure(*args):
            if self.site.closure.call_count == 2:
                raw = self.receipt.read_bytes()
                self.hide(self.receipt)
                seq.adm.create(self.receipt, raw, 0o400)
            return self.site.result

        self.site.closure.side_effect = closure
        self.refusal()

    def test_original_pinned_validation_still_required(self):
        with patch.object(seq.probe.Run, "validate", side_effect=ValueError("pinned")) as check:
            self.refusal()
            check.assert_called_once()


if __name__ == "__main__":
    seq.probe.offline_only([])
    unittest.main()
