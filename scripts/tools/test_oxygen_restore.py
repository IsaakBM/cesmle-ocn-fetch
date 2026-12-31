#!/usr/bin/env python3
# ==============================================================================
#  Exercise incremental Group 8 restoration with miniature private archives
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. No real archives, jobs or network access.
#
#  python3 -IB scripts/tools/test_oxygen_restore.py -v
#  Requires NumPy and netCDF4. Use temporary synthetic fixtures and remove
#  only those fixtures on exit. Results do not authorize a live restoration.
# ==============================================================================

"""Check positive acceptance, interruption, corruption and exclusion boundaries."""

from contextlib import ExitStack, redirect_stderr
import errno
import fcntl
import io
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oxygen_restore as driver
import test_oxygen_restore_verify as fixtures

v = driver.v
p = driver.p


# ==============================================================================
#  1. Reuse the verifier's NetCDF archive, with scaled batch lengths
# ==============================================================================

class Incremental(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.Restoration()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.log = stack.enter_context(redirect_stderr(io.StringIO()))
        self.plan = fixture.plan
        self.archive = fixture.archive
        self.token = "b" * 32
        self.root = p.WORK.parent / (".oxygen-restore-" + self.token)
        stack.enter_context(patch.object(driver.secrets, "token_hex", return_value=self.token))
        stack.enter_context(patch.object(driver, "site", side_effect=lambda path: path.lstat()))
        self.usage = SimpleNamespace(f_flag=0, f_frsize=1, f_bavail=2 * p.RESERVE,
                                     f_files=0, f_ffree=0, f_favail=0)
        stack.enter_context(patch.object(os, "statvfs", return_value=self.usage))
        files = self.plan["files"]
        names = sorted(files, key=lambda n: (n.endswith(".nc"), files[n][1], n))
        groups = [names[a:b] for a, b in zip((0, 53, 60, 83, 94), (53, 60, 83, 94, 96))]
        index = {name: i for i, group in enumerate(groups, 1) for name in group}
        totals = tuple((len(group), sum(files[n][1] for n in group)) for group in groups)
        stack.enter_context(patch.object(p, "batch", side_effect=lambda n, size: index[n]))
        stack.enter_context(patch.object(driver, "BATCHES", totals))
        self.first = self.root / names[53]
        self.part = self.first.with_suffix(".nc.part")
        self.meta = names[:53]

    def resume(self, report, batch=None):
        number = report["batch"] + 1 if batch is None else batch
        return driver.restore(number, self.token, report["inode"], report["acceptance_sha256"])

    def partial(self, data):
        with self.part.open("xb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data)


    # ==========================================================================
    #  2. Admit one batch at a time and require the full verifier for completion
    # ==========================================================================

    def test_metadata_alone_and_all_five_batches(self):
        before = v.snapshot(self.archive, True)
        read = v.read_verified

        def only_metadata(root, name, *args):
            self.assertFalse(name.endswith(".nc"))
            return read(root, name, *args)

        with patch.object(v, "read_verified", only_metadata), patch.object(v, "verify") as full:
            report = driver.restore()
            full.assert_not_called()
        self.assertTrue(report["metadata_verified"])
        self.assertFalse(report["content_verified"])
        self.assertFalse(report["checkpoint_reuse"])
        self.assertEqual(report["files"], 53)
        self.assertEqual(report["bytes"], driver.BATCHES[0][1])
        self.assertEqual(set(v.snapshot(self.root, False)), set(self.meta) | set(self.plan["folders"]) | {"."})
        self.assertEqual(driver.restore(1, self.token, report["inode"]), report)
        with patch.object(v, "verify", wraps=v.verify) as full:
            for batch, count in enumerate((60, 83, 94, 96), 2):
                report = self.resume(report)
                self.assertEqual(report["files"], count)
                self.assertEqual(report["content_verified"], batch == 5)
                self.assertFalse(report["checkpoint_reuse"])
                self.assertEqual(full.call_count, int(batch == 5))
        self.assertEqual(report["bytes"], p.SOURCE_BYTES)
        self.assertEqual(report["netcdf"], 43)
        self.assertEqual(v.snapshot(self.archive, True), before)
        self.assertFalse(list(self.root.rglob("*.part")))
        self.assertFalse(any((self.root / n).exists() for n in v.CONTROLS))

    def test_bad_start_missing_proof_or_skip(self):
        with self.assertRaises(ValueError):
            driver.restore(2)
        self.assertFalse(self.root.exists())
        report = driver.restore()
        for batch, pin in ((2, None), (2, "0" * 64), (3, report["acceptance_sha256"])):
            with self.assertRaises(ValueError):
                driver.restore(batch, self.token, report["inode"], pin)
        with self.assertRaisesRegex(ValueError, "inode"):
            driver.restore(1, self.token, report["inode"] + 1)
        with self.assertRaises(FileExistsError):
            driver.restore()
        self.assertFalse(self.first.exists())

    def test_history_failure_never_releases_science(self):
        with patch.object(v, "history", side_effect=[None, ValueError("broken chain")]):
            with self.assertRaisesRegex(ValueError, "broken chain"):
                driver.restore()
        self.assertFalse(self.first.exists())

    def test_final_failure_cannot_report_success(self):
        report = driver.restore()
        for _ in range(3):
            report = self.resume(report)
        with patch.object(v, "verify", side_effect=ValueError("bad last layer")):
            with self.assertRaisesRegex(ValueError, "last layer"):
                self.resume(report)
        self.assertEqual(len(list(self.root.rglob("*.nc"))), 43)
        with patch.object(driver, "transfer", side_effect=AssertionError("recopy")):
            self.assertTrue(self.resume(report)["content_verified"])


    # ==========================================================================
    #  3. Preserve interrupted work and stop on ambiguous or unsafe state
    # ==========================================================================

    def test_interrupt_metadata_and_resume(self):
        transfer = driver.transfer
        calls = []

        def interrupt(fd, name, *args):
            if len(calls) == 3:
                raise InterruptedError("stop")
            calls.append(name)
            return transfer(fd, name, *args)

        with patch.object(driver, "transfer", interrupt), self.assertRaises(InterruptedError):
            driver.restore()
        before = {n: p.stamp((self.root / n).stat()) for n in calls}
        report = driver.restore(1, self.token, self.root.stat().st_ino)
        self.assertEqual(report["files"], 53)
        self.assertEqual(before, {n: p.stamp((self.root / n).stat()) for n in calls})

    def test_uneven_partial_after_quota_error(self):
        report = driver.restore()

        def failed_write(src, size, dst, prefix):
            dst.write(src.read(317))
            raise OSError(errno.EDQUOT, "synthetic quota")

        with patch.object(p, "stream_sha256", side_effect=failed_write) as stream:
            with self.assertRaises(OSError) as error:
                self.resume(report)
            self.assertEqual(error.exception.errno, errno.EDQUOT)
            self.assertEqual(stream.call_count, 1)
        partial = self.part.stat()
        self.assertEqual(partial.st_size, 317)
        self.assertFalse(self.first.exists())
        self.resume(report)
        self.assertEqual(self.first.stat().st_ino, partial.st_ino)
        self.assertFalse(self.part.exists())

    def test_corrupt_partial_is_preserved(self):
        report = driver.restore()
        self.partial(b"broken prefix")
        before = p.stamp(self.part.stat())
        with self.assertRaisesRegex(ValueError, "prefix mismatch"):
            self.resume(report)
        self.assertEqual(p.stamp(self.part.stat()), before)
        self.assertFalse(self.first.exists())

    def test_memory_pressure_stops_before_any_scientific_bytes(self):
        report = driver.restore()
        with patch.object(p, "CACHE_WINDOW", 1), patch.object(
                p, "check_memory", side_effect=ValueError("low memory")):
            with self.assertRaisesRegex(ValueError, "low memory"):
                self.resume(report)
        self.assertEqual(self.part.stat().st_size, 0)
        self.assertFalse(self.first.exists())

    def test_interruption_between_link_and_unlink_requires_review(self):
        report = driver.restore()
        with patch.object(os, "unlink", side_effect=InterruptedError("interrupted")):
            with self.assertRaises(InterruptedError):
                self.resume(report)
        self.assertTrue(self.first.samefile(self.part))
        with self.assertRaisesRegex(ValueError, "Unsafe entry"):
            self.resume(report)
        self.assertTrue(self.first.samefile(self.part))

    def test_checkpoint_reuse_can_never_be_accepted(self):
        report = driver.restore()
        for _ in range(3):
            report = self.resume(report)
        with patch.object(v, "verify", return_value=dict(content_verified=True, checkpoint_reuse=True)):
            with self.assertRaisesRegex(ValueError, "Full verification failed"):
                self.resume(report)

    def test_final_collision_never_overwrites(self):
        report = driver.restore()
        link = os.link

        def collide(*args, **kwargs):
            self.first.write_bytes(b"keep")
            return link(*args, **kwargs)

        with patch.object(os, "link", collide), self.assertRaises(FileExistsError):
            self.resume(report)
        self.assertEqual(self.first.read_bytes(), b"keep")
        self.assertTrue(self.part.is_file())
        with self.assertRaises(ValueError):
            self.resume(report)

    def test_unsafe_link_and_permission(self):
        report = driver.restore()
        self.root.chmod(0o750)
        with self.assertRaises(ValueError):
            self.resume(report)
        self.root.chmod(0o700)
        self.part.symlink_to(self.archive / "manifest.json")
        with self.assertRaises(ValueError):
            self.resume(report)
        self.assertFalse(self.first.exists())

    def test_conflicting_lock(self):
        report = driver.restore()
        fd = os.open(self.root, p.READ | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                self.resume(report)
        finally:
            os.close(fd)
        self.assertFalse(self.first.exists())

    def test_unknown_inode_reporting_and_real_capacity_shortfalls(self):
        self.usage.f_bavail = p.RESERVE
        with self.assertRaisesRegex(ValueError, "headroom"):
            driver.restore()
        self.usage.f_bavail = 2 * p.RESERVE
        self.usage.f_files = 1000
        with self.assertRaisesRegex(ValueError, "inode"):
            driver.restore()
        self.assertFalse(self.root.exists())

    def test_wrong_archive_or_marker(self):
        with patch.object(v, "ARCHIVE_INODE", 0), self.assertRaises(ValueError):
            driver.restore()
        (self.archive / "COMPLETE.json").write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            driver.restore()
        self.assertFalse(self.root.exists())

    def test_changed_archive_during_transfer(self):
        report = driver.restore()
        stream = p.stream_sha256
        path = self.archive / self.first.relative_to(self.root)

        def change(src, size, dst, prefix):
            result = stream(src, size, dst, prefix)
            path.touch()
            return result

        with patch.object(p, "stream_sha256", change), self.assertRaisesRegex(ValueError, "Unstable"):
            self.resume(report)
        self.assertTrue(self.part.exists())
        self.assertFalse(self.first.exists())

    def test_replaced_root_blocks_writes(self):
        report = driver.restore()
        old = self.root.with_name("displaced")
        self.root.rename(old)
        self.root.mkdir(mode=0o700)
        with self.assertRaisesRegex(ValueError, "inode"):
            self.resume(report)
        self.assertFalse(list(self.root.iterdir()))

    def test_recheck_earlier_bytes_even_with_matching_receipt(self):
        report = driver.restore()
        saved = self.root / "workspace/.ready"
        saved.write_bytes(b"x" * saved.stat().st_size)
        snapshot = v.snapshot(self.root, False)
        report["acceptance_sha256"] = driver.acceptance(self.root, snapshot, self.meta, 1)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.resume(report)
        self.assertFalse(self.first.exists())


if __name__ == "__main__":
    unittest.main()
