#!/usr/bin/env python3
# ==============================================================================
#  Reopen interrupted simulations and reject unsafe continuation
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. No worker, scheduler or network access.
#
#  PAPER_NODE_TABLE=/path/to/step-16-grit-nodes.csv python3 -IB tests/test_paper_monitor.py -v
#  Reads planner pins and local CPU evidence. Writes and removes only private
#  synthetic fixtures in a new temporary directory. Prints test results.
# ==============================================================================

"""Reload the same attempt from disk, even when no monitor object survives."""

from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ocean_pipeline as paper
import paper_monitor as monitor


# ==============================================================================
#  1. Recreate both monitor and simulation for each observation
# ==============================================================================

class Recovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if "PAPER_NODE_TABLE" not in os.environ:
            raise unittest.SkipTest("Set PAPER_NODE_TABLE to the saved Step 16 CSV")
        stack = ExitStack()
        cls.addClassCleanup(stack.close)
        for obj, name in ((subprocess, "Popen"), (socket.socket, "connect"), (os, "system"), (os, "execve")):
            stack.enter_context(patch.object(obj, name, side_effect=AssertionError("Offline only")))
        cls.local = paper.evidence(Path(os.environ["PAPER_NODE_TABLE"]))

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory(dir=monitor.TEMP)))
        self.sandbox = root
        stack.enter_context(patch.object(monitor, "TEMP", root))
        self.request = paper.plan(self.local, "thetao", "IPSL-CM6A-LR", "ssp245", "2050-2060",
                                  "0p05", ["07", "whole", "DJF"])

    def fresh(self):
        return paper.Simulation(self.local, self.request)

    def pause(self, phase):
        # Subtests describing different histories need independent temporary
        # storage. Repeating a selection in the same directory now resumes it.
        temporary = TemporaryDirectory(dir=self.sandbox)
        self.addCleanup(temporary.cleanup)
        monitor.TEMP = Path(temporary.name)
        report = monitor.replay(self.fresh, pause=phase)
        self.assertEqual(report["result"], phase)
        self.token = report["resume"]
        self.root = Path(report["fixture"])

    def reopen(self):
        return monitor.Fixture(self.fresh(), self.root.parent, self.token)

    def resume(self):
        return monitor.replay(self.fresh, resume=self.token)

    def files(self):
        return {p.name: (p.stat().st_ino, p.read_bytes()) for p in self.root.iterdir()}

    def test_resume_after_terminal_or_confirmation_skips_verified_work(self):
        original = monitor.Fixture.append
        events = []

        def record(fixture, phase, index, data):
            events.append((index, phase))
            return original(fixture, phase, index, data)

        for phase in ("accounted", "verified"):
            with self.subTest(phase=phase), patch.object(monitor.Fixture, "append", record):
                events.clear()
                self.pause(phase)
                prior = self.files()
                result = self.resume()
                self.assertEqual(result["result"], "complete")
                self.assertEqual(result["simulated_order"], ["103", "4", "13"])
                self.assertEqual(result["verified"], result["simulated_order"])
                final = self.files()
                for name in prior.keys() - {"head"}:
                    self.assertEqual(prior[name], final[name])
                self.assertEqual(self.resume(), result)
                self.assertEqual(self.files(), final)
                self.assertEqual(events, [(i, p) for i in result["verified"] for p in monitor.PHASES])

    def test_ambiguous_intent_is_never_reissued(self):
        self.pause("intent")
        before = self.files()
        for _ in range(2):
            report = self.resume()
            self.assertEqual(report["unconfirmed_intent"], "103")
            self.assertEqual(report["result"], "withheld")
            self.assertEqual(report["simulated_order"], [])
            self.assertEqual(self.files(), before)

    def test_outstanding_and_late_accounting(self):
        self.pause("released")
        for phase in ("returned", "accounted"):
            before = self.files()
            for _ in range(2):
                report = self.resume()
                self.assertEqual(report["outstanding"], "103")
                self.assertEqual(report["simulated_order"], ["103"])
                self.assertEqual(report["result"], "withheld")
                self.assertEqual(self.files(), before)
            self.reopen().supply("103", phase)
        self.assertEqual(self.resume()["verified"], ["103", "4", "13"])

    def test_interrupt_second_task_and_keep_sparse_prefix(self):
        self.pause("verified")
        self.assertEqual(self.reopen().poll(), "released")
        self.assertEqual(self.resume()["verified"], ["103"])
        self.assertEqual(self.resume()["outstanding"], "4")
        self.reopen().supply("4", "returned")
        self.reopen().supply("4", "accounted")
        self.assertEqual(self.resume()["verified"], ["103", "4", "13"])

    def test_competing_monitor_cannot_enter(self):
        self.pause("accounted")
        with self.reopen().locked(), self.assertRaises(BlockingIOError):
            self.resume()
        self.assertEqual(self.resume()["verified"], ["103", "4", "13"])

    def test_interrupted_head_update_never_reissues(self):
        self.pause("verified")
        io = self.local.observer
        update = io.replace_record

        def interrupt(path, head):
            if head[-1][0] == "4.released":
                raise InterruptedMonitor()
            update(path, head)

        class InterruptedMonitor(Exception):
            pass

        with patch.object(io, "replace_record", interrupt), self.assertRaises(InterruptedMonitor):
            self.resume()
        before = self.files()
        self.assertIn("4.released", before)
        with self.assertRaisesRegex(ValueError, "Content mismatch"):
            self.resume()
        after = self.files()
        self.assertEqual(after.pop("stopped")[1], b"conflict")
        self.assertEqual(after, before)


# ==============================================================================
#  2. Reject conflicts and prevent a clean restart from hiding a failure
# ==============================================================================

    def rejected(self, snapshot):
        with patch.object(monitor.Fixture, "snapshot", return_value=snapshot), self.assertRaises(ValueError):
            self.resume()
        with self.assertRaisesRegex(ValueError, "Stopped"):
            self.resume()
        self.assertFalse((self.root / "4.intent").exists())

    def test_failure_before_startup_or_success_without_return(self):
        for status in ("FAILED|1:0", "CANCELLED|0:0", "COMPLETED|0:0"):
            with self.subTest(status=status):
                self.pause("released")
                current = self.reopen()
                with current.locked():
                    queue, _ = current.snapshot()
                self.rejected((queue, f"700_103|903|{status}|fixture|hpc-01|0|paper-simulation|fixture"))

    def test_missing_prior_confirmation_and_conflicting_scheduler(self):
        for case in ("prior", "duplicate", "active", "restart", "hold", "exit", "node", "job"):
            with self.subTest(case=case):
                self.pause("verified" if case == "prior" else "accounted")
                current = self.reopen()
                with current.locked():
                    queue, row = current.snapshot()
                variants = {
                    "prior": (queue, ""),
                    "duplicate": (queue, row + "\n" + row),
                    "active": (queue + "\n700|103|RUNNING|None|hpc-01|paper-simulation|fixture", row),
                    "restart": (queue, row.replace("|0|paper", "|1|paper")),
                    "hold": (queue.replace("JobHeldUser", "Resources"), row),
                    "exit": (queue, row.replace("0:0", "1:0")),
                    "node": (queue, row.replace("hpc-01", "hpc-12")),
                    "job": (queue, row.replace("|903|", "|902|")),
                }
                self.rejected(variants[case])

    def test_pending_identity_conflict_survives_clean_accounting(self):
        for phase in ("released", "returned", "accounted"):
            for job, node in (("999", "hpc-01"), ("903", "hpc-18")):
                with self.subTest(phase=phase, job=job, node=node):
                    self.pause(phase)
                    queue = "\n".join(f"700|{i}|PENDING|JobHeldUser||paper-simulation|fixture"
                                      for i in ("4", "13"))
                    row = f"700_103|{job}|PENDING|0:0|fixture|{node}|0|paper-simulation|fixture"
                    self.rejected((queue, row))
                    with self.assertRaisesRegex(ValueError, "Stopped"):
                        monitor.replay(self.fresh)
                    self.assertFalse((self.root / "4.intent").exists())

    def test_matching_pending_is_still_unresolved(self):
        self.pause("returned")
        queue = "\n".join(f"700|{i}|PENDING|JobHeldUser||paper-simulation|fixture" for i in ("4", "13"))
        row = "700_103|903|PENDING|0:0|fixture|hpc-01|0|paper-simulation|fixture"
        with patch.object(monitor.Fixture, "snapshot", return_value=(queue, row)):
            self.assertEqual(self.resume()["result"], "withheld")
        self.assertFalse((self.root / "4.intent").exists())
        self.reopen().supply("103", "accounted")
        self.assertEqual(self.resume()["verified"], ["103", "4", "13"])

    def test_tokenless_lookup_rejects_damaged_or_ambiguous_reservation(self):
        for kind in ("extra", "missing", "changed", "reordered"):
            with self.subTest(kind=kind):
                self.pause("verified")
                reservation = self.root.parent / "attempt"
                if kind == "extra":
                    (self.root.parent / "other").mkdir()
                elif kind == "missing":
                    reservation.rename(self.sandbox / "saved")
                elif kind == "changed":
                    reservation.chmod(0o600)
                    reservation.write_bytes(b"0" * 32)
                else:
                    self.request = paper.plan(self.local, "thetao", "IPSL-CM6A-LR", "ssp245",
                                              "2050-2060", "0p05", ["whole", "07", "DJF"])
                with self.assertRaises((OSError, ValueError)):
                    monitor.replay(self.fresh)
                self.assertFalse((self.root / "4.intent").exists())
                self.assertEqual(list(monitor.TEMP.iterdir()), [self.root.parent])

    def test_torn_missing_extra_or_foreign_record(self):
        self.pause("verified")
        foreign = self.root / "103.returned"
        for case in ("pending", "missing", "suffix", "head", "foreign", "link"):
            with self.subTest(case=case):
                self.pause("verified")
                if case == "pending":
                    (self.root / "head.pending").write_bytes(b"partial")
                elif case in ("missing", "suffix"):
                    name = "103.released" if case == "missing" else "103.verified"
                    (self.root / name).rename(monitor.TEMP / name)
                elif case == "head":
                    self.change("head", lambda raw: raw[:-1])
                elif case == "foreign":
                    self.change("103.returned", lambda raw: foreign.read_bytes())
                else:
                    (self.root / "103.returned").rename(monitor.TEMP / "original")
                    (self.root / "103.returned").symlink_to(foreign)
                with self.assertRaises((OSError, ValueError)):
                    self.resume()
                self.assertFalse((self.root / "4.intent").exists())

    def change(self, name, edit):
        path = self.root / name
        before = path.stat()
        raw = path.read_bytes()
        altered = edit(raw)
        self.assertNotEqual(raw, altered)
        path.chmod(0o600)
        path.write_bytes(altered)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

    def test_equal_size_output_and_bad_preflight(self):
        for case in ("output", "cpu", "receipt"):
            with self.subTest(case=case):
                self.pause("verified")
                def damage(raw):
                    if case == "output":
                        start, output = raw.split(b'"output": "{', 1)
                        return start + b'"output": "{' + output.replace(b"700", b"701", 1)
                    if case == "cpu":
                        return raw.replace(b"sse4_2", b"sse4_X")
                    return raw.replace(paper.RECEIPT.encode(), b"f" * 64)
                self.change("103.returned", damage)
                with self.assertRaisesRegex(ValueError, "checkpoint|CPU"):
                    self.resume()

    def test_wrong_plan_missing_attempt_and_drift(self):
        self.pause("verified")
        before = self.files()
        for token in ("../", "f" * 32):
            with self.assertRaises((OSError, ValueError)):
                monitor.replay(self.fresh, resume=token)
        other = paper.plan(self.local, "so", "IPSL-CM6A-LR", "ssp245", "2050-2060",
                           "0p05", ["07", "whole", "DJF"])
        with self.assertRaises(ValueError):
            monitor.replay(lambda: paper.Simulation(self.local, other), resume=self.token)
        self.assertEqual(self.files(), before)
        with patch.object(paper, "worker_digest", return_value="changed"), self.assertRaises(ValueError):
            self.resume()
        self.assertFalse((self.root / "4.intent").exists())

    def test_replay_preserves_scientific_blocks(self):
        for field in ("o2", "ph", "chl", "current_speed"):
            self.request = paper.plan(self.local, field, "IPSL-CM6A-LR", "ssp245", "2050-2060",
                                      "0p05", ["whole"])
            with self.assertRaisesRegex(ValueError, "blocked"):
                monitor.replay(self.fresh, pause="intent")
        self.assertEqual(list(monitor.TEMP.iterdir()), [])


# ==============================================================================
#  3. Interrupt a real offline interpreter before it can print a token
# ==============================================================================

class ProcessRecovery(unittest.TestCase):
    # The parent selects a private fixture and a crash or contention point.
    # The child uses the real CLI and may not connect or start any other process.
    CHILD = """
import os
from pathlib import Path
import sys

def offline(event, args):
    if event in ('subprocess.Popen', 'socket.connect', 'os.exec', 'os.system', 'os.posix_spawn'):
        raise AssertionError('Offline test')

sys.addaudithook(offline)
sys.path.insert(0, str(Path('scripts').resolve()))
import ocean_pipeline
import paper_monitor

paper_monitor.TEMP = Path(sys.argv.pop(1))
interrupt = sys.argv.pop(1)
original = paper_monitor.Fixture.append

def append(self, phase, index, data):
    original(self, phase, index, data)
    if index + '.' + phase == interrupt:
        os._exit(87)

paper_monitor.Fixture.append = append
if interrupt.startswith("wait-"):
    supply = paper_monitor.Fixture.supply

    def rendezvous(self, index, phase):
        if index == "62" and interrupt == "wait-" + phase:
            print("ready", flush=True)
            if sys.stdin.readline().strip() != "continue":
                raise RuntimeError("Missing test signal")

            def report_lock(event, args):
                if event == "fcntl.flock":
                    print("locking", flush=True)

            sys.addaudithook(report_lock)
        return supply(self, index, phase)

    paper_monitor.Fixture.supply = rendezvous
ocean_pipeline.main()
"""

    def setUp(self):
        if "PAPER_NODE_TABLE" not in os.environ:
            self.skipTest("Set PAPER_NODE_TABLE to the saved Step 16 CSV")
        temp = TemporaryDirectory(dir=monitor.TEMP)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def command(self, interrupt, *options):
        return [
            sys.executable, "-IB", "-c", self.CHILD, str(self.root), interrupt, "replay",
            "--node-table", str(Path(os.environ["PAPER_NODE_TABLE"]).resolve()),
            "--variable", "so", "--model", "CNRM-ESM2-1", "--scenario", "ssp585",
            "--window", "2090-2100", "--resolution", "0p05", "--periods", "SON,02,whole",
            *options,
        ]

    def invoke(self, *options, interrupt=""):
        result = subprocess.run(self.command(interrupt, *options), cwd=paper.ROOT,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 87 if interrupt else 0, result.stderr)
        if interrupt:
            self.assertEqual(result.stdout, "")
            return
        return json.loads(result.stdout)["simulation"]

    def records(self):
        return {p.relative_to(self.root): (p.stat().st_ino, p.read_bytes())
                for p in self.root.rglob("*") if p.is_file() and p.name != "head"}

    def contend(self, phase, stop=False):
        # Hold the real directory lock in the parent only after the child
        # has issued 62. No mocked lock or fixed delay chooses the ordering.
        command = self.command("wait-" + phase)
        with subprocess.Popen(command, cwd=paper.ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as driver:
            try:
                self.assertTrue(select.select([driver.stdout], [], [], 15)[0])
                self.assertEqual(driver.stdout.readline().strip(), "ready")
                release, = self.root.rglob("62.released")
                folder = release.parent
                fd = os.open(folder, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    before = self.records()
                    driver.stdin.write("continue\n")
                    driver.stdin.flush()
                    self.assertTrue(select.select([driver.stdout], [], [], 15)[0])
                    self.assertEqual(driver.stdout.readline().strip(), "locking")
                    with self.assertRaises(subprocess.TimeoutExpired):
                        driver.wait(timeout=0.2)
                    self.assertEqual(self.records(), before)
                    if stop:
                        with (folder / "stopped").open("xb") as marker:
                            marker.write(b"conflict")
                finally:
                    os.close(fd)
                _, error = driver.communicate(timeout=15)
                self.assertEqual(driver.returncode, 2 if stop else 0, error)
                if stop:
                    self.assertIn("Stopped simulation", error)
                    self.assertFalse((folder / "62.returned").exists())
                    self.assertFalse((folder / "8.intent").exists())
                    return
            finally:
                if driver.poll() is None:
                    driver.kill()
                    driver.communicate()

        complete = self.records()
        self.assertEqual(before, {p: complete[p] for p in before})
        for event in monitor.PHASES:
            self.assertCountEqual([p.stem for p in complete if p.suffix == "." + event], ["44", "62", "8"])
        self.assertEqual(self.invoke()["verified"], ["44", "62", "8"])
        self.assertEqual(self.records(), complete)

    def test_return_waits_for_competing_reader(self):
        self.contend("returned")

    def test_accounting_waits_for_competing_reader(self):
        self.contend("accounted")

    def test_stop_while_return_waits_blocks_the_append(self):
        self.contend("returned", stop=True)

    def test_reopen_verified_group_without_any_token(self):
        self.invoke(interrupt="44.verified")
        before = self.records()
        self.assertEqual(sum(p.name == "44.verified" for p in before), 1)
        result = self.invoke()
        self.assertEqual(result["verified"], ["44", "62", "8"])
        self.assertEqual(result["result"], "complete")
        complete = self.records()
        self.assertEqual(before, {p: complete[p] for p in before})
        for kind in ("intent", "released", "returned", "accounted", "verified"):
            self.assertCountEqual([p.stem for p in complete if p.suffix == "." + kind], ["44", "62", "8"])
        self.assertEqual(self.invoke(), result)
        self.assertEqual(self.invoke("--resume", result["resume"]), result)
        self.assertEqual(self.records(), complete)

    def test_no_reissue_when_process_dies_with_outstanding_release(self):
        self.invoke(interrupt="62.released")
        before = self.records()
        for _ in range(2):
            result = self.invoke()
            self.assertEqual(result["result"], "withheld")
            self.assertEqual(result["verified"], ["44"])
            self.assertEqual(result["outstanding"], "62")
            self.assertEqual(result["simulated_order"], ["44", "62"])
            self.assertEqual(self.records(), before)


if __name__ == "__main__":
    unittest.main()
