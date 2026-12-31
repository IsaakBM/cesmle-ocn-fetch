#!/usr/bin/env python3
# ==============================================================================
#  Exercise the group 8 preservation utility with tiny offline trees
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. These tests cannot authorize a live copy.
#
#  python3 -IB scripts/tools/test_oxygen_preserve.py -v
#  Python 3.9+ on Unix. No external inputs. Writes disposable synthetic files
#  only. Reports test results and removes the local fixtures on exit.
# ==============================================================================

"""Exercise the actual copy and recovery paths, using synthetic checkpoint bytes."""

from contextlib import ExitStack, redirect_stdout
import errno
import fcntl
import io
import json
import os
from pathlib import Path
import stat
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oxygen_preserve as backup

REAL_SITE = backup.check_site


# ==============================================================================
#  1. Build all 43 tiny payloads and the original chain structure offline
# ==============================================================================

def receipt(path, data):
    path.write_bytes(backup.encode(dict(record=data, sha256=backup.sha(backup.encode(data)))))
    return backup.sha(path.read_bytes())


def fixtures(work, state):
    token = "synthetic only"
    (work / ".ready").write_text(token)
    context = "group-eight-fixture"
    sequence = iter(range(1, 44))

    def stage(parent, name, keys, dependency):
        outputs = {}
        for key in keys:
            folder = parent / key
            folder.mkdir(parents=True)
            path = folder / "sample.nc"
            data = b"x" * next(sequence)
            path.write_bytes(data)
            # Use a different device ID as observed across GRIT nodes.

            identity = [999] + backup.stamp(path.stat())[:4]
            outputs[key] = [path.name, [identity, backup.sha(data)]]
        record = dict(outputs=outputs, context=backup.sha(backup.encode(dependency)))
        receipt(parent / (name + ".json"), record)
        return record, {key: entry[1] for key, entry in outputs.items()}

    targets, members = {}, {}
    for model in backup.MODELS:
        raw, prior = {}, {}
        for name, keys in (("delta", ["native", "quarter"]), ("addition", ["fine"]),
                           ("remap", ["raw"]), ("restore", ["coarse"])):
            prior, outputs = stage(work / model, name, keys, prior)
            raw.update(outputs)
        _, released = stage(work / model / "release", "provenance", ["fine", "coarse"],
                            [context, model, raw])
        for kind in ("native", "quarter"):
            targets[model + "/" + kind] = raw[kind][1]
        for key, grid in backup.GRIDS.items():
            members[model, grid] = released[key]
            targets[model + "/" + key] = targets[model + "/" + grid] = released[key][1]
    for grid in ("0p05", "0p25"):
        inputs = {m: members[m, grid] for m in backup.MODELS}
        _, stats = stage(work / grid, "ensemble", ["model_count", "model_mean", "model_sd", "wet"],
                         [context, grid, inputs])
        targets.update({grid + "/" + key: value[1] for key, value in stats.items()})

    (state / "pilot.lock").touch()
    logs = state / "attempt-synthetic"
    for i in range(22):
        path = logs / backup.MODELS[i % 5] / f"{i}.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"sample log")
    return {
        "workspace.json": receipt(state / "workspace.json", dict(
            token=token, inode=work.stat().st_ino, path=str(work), context=context)),
        "intent.json": receipt(state / "intent.json", dict(context=context)),
        "validated.json": receipt(state / "validated.json", dict(
            job="1368228", code=backup.REFERENCE, group=["ssp585", "2090-2100", ""], outputs=targets)),
    }


def rights(mask, flags=0):
    return struct.pack(">IIIII", 1, 0, flags, mask, 6) + b"GROUP@\0\0"


def space(available=3 * 1024**4, inodes=5000):
    return SimpleNamespace(f_flag=0, f_favail=inodes, f_bavail=available, f_frsize=1)


class Preserve(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.base = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.work, self.state, self.archive = [self.base / n for n in ("work", "state", "archive")]
        for path in (self.work, self.state, self.archive):
            path.mkdir(mode=0o700)
        pins = fixtures(self.work, self.state)
        size = sum(p.stat().st_size for root in (self.work, self.state)
                   for p in root.rglob("*") if p.is_file())
        stack.enter_context(patch.multiple(
            backup, WORK=self.work, STATE=self.state, ARCHIVE=self.archive, PINS=pins, LOG_DIR="attempt-synthetic",
            ARCHIVE_INODE=self.archive.stat().st_ino, WORK_INODE=self.work.stat().st_ino,
            SOURCE_BYTES=size, BLOCK=4, LIMITS=(7, 30, 41)))
        self.first = self.work / backup.MODELS[0] / "native/sample.nc"
        self.second = self.work / backup.MODELS[0] / "quarter/sample.nc"
        self.site = stack.enter_context(patch.object(backup, "check_site"))
        self.acl = stack.enter_context(patch.object(os, "getxattr", create=True,
                                                   return_value=rights(0x120080)))
        self.space = stack.enter_context(patch.object(os, "statvfs", return_value=space()))
        stack.enter_context(redirect_stdout(io.StringIO()))

    def start(self):
        self.token, self.pin = backup.preserve(1)
        self.root = self.archive / ("oxygen-preservation-1368228-" + self.token)
        self.final = self.root / "workspace" / self.first.relative_to(self.work)
        self.part = self.final.with_suffix(".nc.part")

    def resume(self, through=2):
        return backup.preserve(through, self.token, self.pin)

    def partial(self, data):
        with self.part.open("xb") as out:
            os.fchmod(out.fileno(), 0o600)
            out.write(data)


    # ==========================================================================
    #  2. Check scope, pinned identities and private, non-overwriting output
    # ==========================================================================

    def test_all_batches_and_originals_unchanged(self):
        before = backup.scan()
        self.start()
        self.assertFalse(self.final.exists())
        for number, count in enumerate((7, 30, 41, 43), 2):
            self.assertFalse((self.root / "COMPLETE.json").exists())
            self.resume(number)
            self.assertEqual(len(list(self.root.rglob("*.nc"))), count)
        self.assertEqual(backup.scan(), before)
        self.assertFalse((self.root / "recovery-state/pilot.lock").exists())
        self.assertFalse(list(self.root.rglob("*.part")))
        complete = json.loads((self.root / "COMPLETE.json").read_bytes())
        self.assertEqual(complete, dict(manifest_sha256=self.pin, files=96, bytes=backup.SOURCE_BYTES))
        for name in before[0]:
            original = backup.source_path(name)
            path = self.root / name
            self.assertEqual(original.read_bytes(), path.read_bytes())
            self.assertFalse(original.samefile(path))
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        with self.assertRaisesRegex(ValueError, "Already complete"):
            self.resume(5)

    def test_live_site_rejects_same_filesystem(self):
        with self.assertRaisesRegex(ValueError, "archive location"):
            REAL_SITE()

    def test_cli_requires_acknowledgement_and_pins(self):
        for args in (["--start"], ["--resume", "x", "--accept-unknown-quota"],
                     ["--start", "--accept-unknown-quota", "--through-batch", "5"]):
            with patch.object(sys, "argv", ["test", *args]), patch.object(sys, "stderr", io.StringIO()):
                with self.assertRaises(SystemExit):
                    backup.main()
        self.assertFalse(list(self.archive.iterdir()))

    def test_unsafe_acl_blocks_before_data(self):
        self.acl.return_value = rights(0x1200e7)
        with self.assertRaisesRegex(ValueError, "Non-owner"):
            backup.preserve(1)
        self.assertFalse(list(self.archive.rglob("manifest.json")))

    def test_inherit_only_acl_does_not_grant_effective_access(self):
        self.acl.return_value = rights(0x1200e7, 11)
        self.start()
        self.assertEqual(stat.S_IMODE(self.root.stat().st_mode), 0o700)

    def test_bad_original_receipt(self):
        receipt(self.state / "intent.json", dict(context="x" * len("group-eight-fixture")))
        with self.assertRaisesRegex(ValueError, "Changed intent"):
            backup.preserve(1)
        self.assertFalse(list(self.archive.iterdir()))

    def test_unexpected_journal(self):
        (self.state / "publishing.json").write_bytes(b"{}")
        with self.assertRaises(ValueError):
            backup.preserve(1)
        self.assertFalse(list(self.archive.iterdir()))

    def test_source_links(self):
        alias = self.state / "alias"
        alias.symlink_to(self.first)
        with self.assertRaises(ValueError):
            backup.preserve(1)
        alias.unlink()
        os.link(self.first, alias)
        with self.assertRaises(ValueError):
            backup.preserve(1)

    def test_redirected_destination(self):
        self.start()
        self.part.symlink_to(self.first)
        with self.assertRaisesRegex(ValueError, "Link"):
            self.resume()
        self.assertEqual(self.first.read_bytes(), b"x")

    def test_exclusive_attempt_and_wrong_resume(self):
        self.start()
        with patch.object(backup.secrets, "token_hex", return_value=self.token):
            with self.assertRaises(FileExistsError):
                backup.preserve(1)
        with self.assertRaisesRegex(ValueError, "Wrong attempt"):
            backup.preserve(2, self.token, "0" * 64)
        with self.assertRaisesRegex(ValueError, "Invalid attempt"):
            backup.preserve(2, "../escape", self.pin)
        self.assertFalse(self.final.exists())

    def test_concurrent_resume_blocked(self):
        self.start()
        with (self.root / ".archive.lock").open("r+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                self.resume()
        self.assertFalse(self.final.exists())


    # ==========================================================================
    #  3. Interrupt writes and verify conservative continuation under failure
    # ==========================================================================

    def test_quota_or_disk_error_no_retry(self):
        self.start()
        real = backup.os.fsync
        for code in (errno.EDQUOT, errno.ENOSPC, errno.EIO):
            def fail(fd):
                if stat.S_ISREG(os.fstat(fd).st_mode):
                    raise OSError(code, "synthetic filesystem failure")
                return real(fd)

            with patch.object(backup.os, "fsync", side_effect=fail), self.assertRaises(OSError) as error:
                self.resume()
            self.assertEqual(error.exception.errno, code)
            self.assertTrue(self.part.exists())
            self.assertFalse(self.final.exists())
            self.assertFalse((self.root / "COMPLETE.json").exists())
        self.resume()
        self.assertEqual(self.final.read_bytes(), b"x")

    def test_capacity_and_budget(self):
        for limited in (space(backup.RESERVE), space(inodes=0)):
            self.space.return_value = limited
            with self.assertRaises(ValueError):
                backup.preserve(1)
        self.space.return_value = space()
        with patch.object(backup, "BUDGET", 1), self.assertRaisesRegex(ValueError, "budget"):
            backup.preserve(1)
        self.assertFalse(list(self.archive.iterdir()))

    def test_interrupted_partial_resumes_after_prefix_validation(self):
        self.start()
        self.final.write_bytes(b"x")
        self.final.chmod(0o600)
        second = self.root / "workspace" / self.second.relative_to(self.work)
        self.part = second.with_suffix(".nc.part")
        self.partial(b"x")
        before = self.part.stat().st_ino
        self.resume()
        self.assertEqual(second.read_bytes(), b"xx")
        self.assertEqual(second.stat().st_ino, before)
        self.assertFalse(self.part.exists())

    def test_corrupt_partial_preserved(self):
        self.start()
        self.partial(b"z")
        with self.assertRaisesRegex(ValueError, "prefix mismatch"):
            self.resume()
        self.assertEqual(self.part.read_bytes(), b"z")
        self.assertFalse(self.final.exists())

    def test_interruption_between_link_and_cleanup(self):
        self.start()
        self.partial(b"x")
        os.link(self.part, self.final)
        self.resume()
        self.assertFalse(self.part.exists())
        self.assertEqual(self.final.stat().st_nlink, 1)

    def test_completion_marker_cleanup_rechecks_all_files(self):
        self.start()
        for number in (2, 3, 4):
            self.resume(number)
        original = Path.unlink

        def interrupt(path, *args, **kwargs):
            if path.name == "COMPLETE.json.part":
                raise InterruptedError("after final link")
            original(path, *args, **kwargs)

        with patch.object(Path, "unlink", interrupt), self.assertRaises(InterruptedError):
            self.resume(5)
        self.assertTrue((self.root / "COMPLETE.json").samefile(self.root / "COMPLETE.json.part"))
        self.resume(5)
        self.assertFalse((self.root / "COMPLETE.json.part").exists())
        self.assertTrue((self.root / "COMPLETE.json").is_file())

    def test_batch_skip_rejected(self):
        self.start()
        with self.assertRaisesRegex(ValueError, "skip"):
            self.resume(5)
        self.assertFalse(self.final.exists())

    def test_headroom_lost_between_files(self):
        self.start()
        self.space.side_effect = lambda *args: space(backup.RESERVE - 1) if self.final.exists() else space()
        with self.assertRaisesRegex(ValueError, "reserve"):
            self.resume()
        self.assertEqual(list(self.root.rglob("*.nc")), [self.final])
        self.assertFalse((self.root / "COMPLETE.json").exists())

    def test_colliding_final_name(self):
        self.start()
        real = os.link

        def collision(src, dst, **kwargs):
            self.final.write_bytes(b"untouched")
            real(src, dst, **kwargs)

        with patch.object(os, "link", side_effect=collision), self.assertRaises(FileExistsError):
            self.resume()
        self.assertEqual(self.final.read_bytes(), b"untouched")
        self.assertTrue(self.part.exists())

    def test_changed_manifest(self):
        self.start()
        (self.root / "manifest.json").write_bytes(b"bad")
        with self.assertRaises(ValueError):
            self.resume()
        self.assertFalse(self.final.exists())

    def test_damaged_completed_file_stops_continuation(self):
        self.start()
        (self.root / "workspace/.ready").write_bytes(b"!" * len("synthetic only"))
        with self.assertRaisesRegex(ValueError, "Archive checksum"):
            self.resume()
        self.assertFalse(self.final.exists())

    def test_wrong_scientific_bytes_even_with_matching_metadata(self):
        self.start()
        real = backup.source

        def changed(name, expected):
            if name == str(self.final.relative_to(self.root)):
                return io.BytesIO(b"y")
            return real(name, expected)

        with patch.object(backup, "source", side_effect=changed), self.assertRaisesRegex(
                ValueError, "Source checksum"):
            self.resume()
        self.assertFalse(self.final.exists())
        self.assertFalse((self.root / "COMPLETE.json").exists())

    def test_changed_source_identity(self):
        self.start()
        self.first.write_bytes(b"new")
        with self.assertRaises(ValueError):
            self.resume()
        self.assertFalse(self.final.exists())


    # ==========================================================================
    #  4. Simulate Linux cache accounting around real local file transfers
    # ==========================================================================

    def cache_fixture(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        membership = self.base / "cgroup"
        membership.write_text("0::/allocation/task\n")
        root = self.base / "limits"
        job = root / "allocation"
        (job / "task").mkdir(parents=True)
        (job / "task/memory.max").write_text("max")
        (job / "memory.max").write_text(str(backup.GIB))
        self.current = job / "memory.current"
        self.current.write_text("0")
        self.window = 32 * 1024
        stack.enter_context(patch.multiple(backup, CGROUP_FILE=membership, CGROUP_ROOT=root,
                                           CACHE_WINDOW=self.window, BLOCK=8192))
        stack.enter_context(patch.object(os, "POSIX_FADV_DONTNEED", 4, create=True))
        self.advise = stack.enter_context(patch.object(os, "posix_fadvise", create=True))

        self.data = bytes(range(251)) * 300
        self.original = self.work / "large.nc"
        self.original.write_bytes(self.data)
        self.identity = backup.stamp(self.original.stat())
        attempt = stack.enter_context(backup.attempt("a" * 32))
        backup.anchor(attempt, True)
        Path("workspace").mkdir(mode=0o700)
        self.final = Path("workspace/large.nc")
        self.part = Path("workspace/large.nc.part")

    def copy_fixture(self):
        backup.transfer(str(self.final), self.identity, backup.sha(self.data))

    def test_sync_precedes_cache_release_and_reopened_hashes_are_bounded(self):
        self.cache_fixture()
        events = []
        real_sync = os.fsync

        def sync(fd):
            real_sync(fd)
            if stat.S_ISREG(os.fstat(fd).st_mode):
                events.append(("sync", os.fstat(fd).st_size))

        def advise(fd, start, length, mode):
            self.assertEqual(mode, os.POSIX_FADV_DONTNEED)
            side = "source" if os.path.samestat(os.fstat(fd), self.original.stat()) else "archive"
            events.append((side, start, length))

        self.advise.side_effect = advise
        with patch.object(os, "fsync", sync):
            self.copy_fixture()
            self.copy_fixture()
        windows = [(i, min(self.window, len(self.data) - i))
                   for i in range(0, len(self.data), self.window)]
        expected = []
        for start, length in windows:
            expected.extend([("sync", start + length), ("source", start, length),
                             ("archive", start, length)])
        # Reopen the partial and final name, then recheck both files on continuation.

        for side in ("archive", "archive", "source", "archive"):
            expected.extend((side, start, length) for start, length in windows)
        self.assertEqual(events, expected)
        self.assertEqual(self.final.read_bytes(), self.data)

    def test_retained_cache_stops_then_resumes_verified_partial(self):
        self.cache_fixture()

        def retained(*args):
            self.current.write_text(str(backup.GIB - backup.MEMORY_RESERVE + 1))

        self.advise.side_effect = retained
        with self.assertRaisesRegex(ValueError, "memory headroom"):
            self.copy_fixture()
        self.assertEqual(self.part.read_bytes(), self.data[:self.window])
        inode = self.part.stat().st_ino
        self.assertFalse(self.final.exists())
        self.current.write_text("0")
        self.advise.side_effect = None
        self.copy_fixture()
        self.assertEqual(self.final.stat().st_ino, inode)
        self.assertEqual(self.final.read_bytes(), self.data)
        self.assertEqual(backup.stamp(self.original.stat()), self.identity)
        self.assertFalse(self.part.exists())

    def test_unaligned_partial_checks_every_byte_before_append(self):
        self.cache_fixture()
        prefix = self.data[:self.window + 317]
        self.partial(prefix[:-1] + bytes([prefix[-1] ^ 1]))
        before = self.part.read_bytes()
        with self.assertRaisesRegex(ValueError, "prefix mismatch"):
            self.copy_fixture()
        self.assertEqual(self.part.read_bytes(), before)
        self.assertFalse(self.final.exists())

    def test_missing_accounting_blocks_large_transfers(self):
        self.cache_fixture()
        self.current.unlink()
        with self.assertRaises(FileNotFoundError):
            self.copy_fixture()
        self.assertEqual(self.part.stat().st_size, 0)
        self.assertFalse(self.final.exists())

    def test_cache_advice_error_preserves_partial(self):
        self.cache_fixture()
        self.advise.side_effect = OSError(errno.EIO, "synthetic cache failure")
        with self.assertRaises(OSError):
            self.copy_fixture()
        self.assertEqual(self.advise.call_count, 1)
        self.assertEqual(self.part.read_bytes(), self.data[:self.window])
        self.assertFalse(self.final.exists())


if __name__ == "__main__":
    unittest.main()
