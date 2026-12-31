#!/usr/bin/env python3
# ==============================================================================
#  Reproduce withheld, failed and successful task admissions without Slurm
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. This simulation cannot approve live releases.
#
#  python3 -IB scripts/tools/test_oxygen_admission.py -v
#  Use the local paths in docs/oxygen_admission.md. Only temporary synthetic
#  controller state and tiny stand-in products are written. No scientific runs.
# ==============================================================================

"""Replay sparse, out-of-order tasks using pinned local sources and a marker."""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oxygen_admission as adm
import oxygen_supervised as adapter
import oxygen_task_guard as guard
import oxygen_validation as baseline
import test_oxygen_compatibility as fixtures


# ==============================================================================
#  1. Model the independent states of a sparse queue and delayed accounting
# ==============================================================================

GROUPS = [2, 9, 152]
NODE = "test1.test"


def job(index):
    return str(600 + int(index))


def account(index, status="RUNNING", code="0:0", cluster="local", restarts="0"):
    return f"501_{index}|{job(index)}|{status}|{code}|{cluster}|{NODE}|{restarts}|o2-rebuild|grit_nodes"


class Scheduler:
    def __init__(self):
        self.queue = {str(i): ("PENDING", "JobHeldUser") for i in GROUPS}
        self.rows = {}
        self.releases = []

    def release(self, array, index):
        if array != "501" or self.queue[index] != ("PENDING", "JobHeldUser"):
            raise AssertionError("Invalid release")
        self.releases.append(index)
        self.queue[index] = ("RUNNING", "None")
        self.rows[index] = account(index)

    def snapshot(self, array):
        if array != "501":
            raise AssertionError("Wrong array")
        queue = [f"501|{i}|{state}|{reason}|{NODE}|o2-rebuild|grit_nodes"
                 for i, (state, reason) in self.queue.items()]
        return "\n".join(queue), "\n".join(self.rows.values())


class Admission(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        baseline.offline_only([])
        cls.verified = baseline.baseline()
        cls.launchers = Path(fixtures.SCRIPTS).resolve() / "slurm_v3"

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(subprocess, "Popen", side_effect=AssertionError(
            "No external process allowed")))
        self.base = adapter.reference()
        stack.enter_context(patch.multiple(fixtures, adapter=self.base, SCRIPTS=self.launchers))
        self.fixture = f = fixtures.Integration()
        stack.callback(f.doCleanups)
        f.setUp()
        self.scheduler = Scheduler()
        self.markers = []
        self.cp = self.verified.cp
        self.state = f.home / adm.STATE
        self.path = self.state / "remaining/current.json"
        self.path.parent.mkdir(parents=True)
        previous = {}
        for i in set(range(153)) - set(GROUPS):
            path = self.published(i)
            path.parent.mkdir()
            self.cp.save(path, dict(synthetic=i))
            previous[str(i)] = fixtures.sha(path)
        self.plan = dict(groups=GROUPS, prior=previous, reference=previous.pop("8"), slots=1,
                         token="1" * 32, recheck=[], capacity_reviewed=False,
                         worker=self.base.WORKER, kit=self.base.INVENTORY)
        self.initial = dict(plan=self.plan, array=None, active={}, verified=False, finished={}, halted=None)
        self.work = adm.reserve()
        self.cp.save(self.path, self.initial)
        os.environ.update(O2_BUNDLE_SHA256=self.base.WORKER, O2_PLAN_SHA256=self.cp.digest(self.plan))
        for name in adm.LAUNCHERS:
            shutil.copyfile(f.scripts / name, self.work / name)
        os.chdir(f.root)
        self.options = ["--source", str(f.paths["source"]), "--work", str(self.work),
                        "--release", str(f.paths["release"]), "--receipt", self.base.RECEIPT,
                        "--pixi", str(f.paths["pixi"]), "--evidence", str(f.evidence),
                        "--evidence-sha256", self.base.NODE_AUDIT]
        self.controller = self.pinned_controller()

    def published(self, index):
        return self.state / f"group-{int(index):03d}/published.json"

    def pinned_controller(self):
        common = SimpleNamespace(
            ROOT=self.fixture.root, STATE=self.state, PIN=self.base.WORKER, cp=self.cp,
            require=adm.require, b=self.verified.products, folder=lambda i: self.published(i).parent,
            p=SimpleNamespace(command=self.command, sha=fixtures.sha),
            r=SimpleNamespace(SLOT_LIMITS=(1, 2, 3, 4), allocation=lambda *a: None, run=self.marker))
        manage = SimpleNamespace(check_storage=lambda slots: None, audit=lambda *a, **kw: None)
        controller = baseline.module("remaining", self.verified.controller,
                                     {"common": common, "manage": manage})
        controller.published = lambda i: fixtures.sha(self.published(i))
        return controller

    def command(self, *args):
        if args[0] in ("hostname", "sha256sum"):
            return ""
        self.assertEqual(args, ("sacct", "-XnP", "-j", "501", "-o", "JobID,State,ExitCode"))
        rows = "\n".join(f"501_{i}|{'RUNNING' if i in self.scheduler.queue else 'COMPLETED'}|0:0"
                         for i in self.scheduler.rows)
        rows = getattr(self, "controller_rows", rows)
        with patch.object(self.scheduler, "call", return_value=rows, create=True), \
                redirect_stdout(io.StringIO()) as output:
            guard.accounting(adm, self.work, self.scheduler, list(args[1:]))
        self.assertEqual(output.getvalue(), rows)
        return rows

    def marker(self, args):
        self.assertEqual(self.journal()["phase"], "claimed")
        self.markers.append(args.index)
        folder = self.published(args.index).parent
        folder.mkdir()
        targets, outputs, stamps = {}, {}, {}
        for n in range(38):
            path = folder / f"synthetic-{n}"
            path.write_bytes(b"A" * 8192)
            info = path.stat()
            key = str(n)
            targets[key] = str(path)
            outputs[key] = fixtures.sha(path)
            stamps[key] = [[info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns], outputs[key]]
        report = dict(job=job(args.index), code=self.base.WORKER, outputs=outputs,
                      group=self.verified.products.GROUPS[args.index])
        self.cp.save(self.published(args.index), dict(report=report, targets=targets, published=stamps))

    def journal(self):
        return adm.Journal(self.work).state

    def request(self, slots=1):
        args = self.controller.request(GROUPS, slots)[1:]
        return adapter.prepare_request(self.work, self.base, args, self.options,
                                       ["test1.test", "test2.test"], [NODE], "local", self.fixture.tools)

    def arm(self):
        request = self.request()
        import submit_slurm as submit
        with patch.object(sys, "argv", request[2:]), redirect_stderr(io.StringIO()), \
                redirect_stdout(io.StringIO()) as stdout, \
                patch.object(subprocess, "check_output", return_value="\n".join(
                    [NODE, "test2.test", *self.fixture.exclusions])), \
                patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(
                    [], 0, stdout=b"501;local\n")) as call:
            submit.main()
        call.assert_called_once()
        command = call.call_args.args[0]
        self.assertIn("--hold", command)
        self.assertIn("--no-requeue", command)
        self.assertIn("--array=2,9,152%1", command)
        self.assertIn("--export=NIL", command)
        self.assertEqual(command[command.index("--startup-attempt") + 1], self.work.name)
        self.argv = command[command.index(str(self.fixture.scripts / "run_slurm.py")):]
        adapter.confirm(self.work, stdout.getvalue().encode(), 0)
        self.cp.save(self.path, dict(self.initial, array="501"))
        adapter.arm(self.work)

    def launch(self, index=152, node=NODE):
        f = self.fixture
        os.chdir(self.work)
        env = dict(SLURM_JOB_ID=job(index), SLURM_CLUSTER_NAME="local", SLURM_ARRAY_JOB_ID="501",
                   SLURM_ARRAY_TASK_ID=str(index), SLURM_ARRAY_TASK_COUNT="3",
                   SLURM_JOB_NAME=adm.JOB, SLURM_JOB_NODELIST=node, SLURM_JOB_NUM_NODES="1",
                   SLURM_CPUS_PER_TASK="2", SLURM_MEM_PER_NODE="524288",
                   SLURM_JOB_PARTITION="grit_nodes", SLURM_SUBMIT_DIR=str(f.root))
        f.probe.side_effect = lambda env, pkg, result, *a: result.update(numpy_check="passed")
        with patch.dict(os.environ, env, clear=True), patch.object(sys, "argv", self.argv), \
                patch.object(os, "uname", return_value=SimpleNamespace(nodename="test1")), \
                patch.object(os, "execvpe") as execute, redirect_stdout(io.StringIO()):
            f.batch.main()
        execute.assert_called_once()
        _, cmd, child = execute.call_args.args
        self.assertEqual(cmd[1], str(self.work / "oxygen_task_guard.py"))
        child["OCEAN_RELEASE_LOCK"] = self.base.LOCK
        return child

    def handoff(self, env, execute=None):
        def original(state):
            self.controller.task(SimpleNamespace(slots=1, apply=True))
        with patch.dict(os.environ, env, clear=True), redirect_stdout(io.StringIO()):
            guard.guarded(adm, self.work, self.scheduler, env, execute or original)

    def tick(self, index=None):
        return adm.tick(self.work, self.scheduler, index)

    def start(self):
        self.arm()
        self.assertEqual(self.tick(152), "released")
        return self.launch()


    # ==========================================================================
    #  2. Require successful science, immutable records and exact terminal evidence
    # ==========================================================================

    def test_sparse_out_of_order_positive_control(self):
        self.arm()
        for index in (152, 2, 9):
            self.assertEqual(self.tick(index), "released")
            self.handoff(self.launch(index))
            self.assertEqual(self.tick(), "unresolved")
            del self.scheduler.queue[str(index)]
            self.scheduler.rows[str(index)] = account(index, "COMPLETED")
            self.assertEqual(self.tick(), "complete" if index == 9 else "reconciled")
        self.assertEqual(self.markers, [152, 2, 9])
        self.assertEqual(self.scheduler.releases, ["152", "2", "9"])
        self.assertEqual(self.tick(), "complete")
        self.assertNotEqual(adm.reserve(), self.work)
        with self.assertRaisesRegex(ValueError, "Superseded"):
            self.tick()

    def test_pre_start_failure_with_only_current_row(self):
        self.arm()
        self.tick(152)
        del self.scheduler.queue["152"]
        self.scheduler.rows.clear()
        self.assertEqual(self.tick(), "unresolved")
        self.scheduler.rows["2"] = account(2)
        with self.assertRaises(ValueError):
            self.tick()
        self.assertEqual(self.journal()["phase"], "halted")
        self.assertEqual(self.scheduler.releases, ["152"])
        self.assertFalse(self.markers)

    def test_preflight_failure_overrides_stale_running(self):
        self.arm()
        self.tick(152)
        with self.assertRaisesRegex(ValueError, "Unverified Slurm allocation"):
            self.launch(node="unknown")
        del self.scheduler.queue["152"]
        with self.assertRaisesRegex(ValueError, "failed launcher preflight"):
            self.tick()
        self.assertFalse(self.markers)
        self.assertEqual(self.scheduler.releases, ["152"])

    def test_stale_running_without_start_then_visible_failure(self):
        self.arm()
        self.tick(152)
        del self.scheduler.queue["152"]
        self.assertEqual(self.tick(), "unresolved")
        self.scheduler.rows["152"] = account(152, "FAILED", "1:0")
        with self.assertRaises(ValueError):
            self.tick()
        self.assertEqual(self.scheduler.releases, ["152"])
        self.assertFalse(self.markers)

    def test_completed_without_start_or_exit_does_not_clear_intent(self):
        self.arm()
        self.tick(152)
        del self.scheduler.queue["152"]
        self.scheduler.rows["152"] = account(152, "COMPLETED")
        with self.assertRaisesRegex(ValueError, "without guarded exit"):
            self.tick()
        self.assertEqual(self.journal()["phase"], "halted")

    def test_conflicting_accounting_stays_halted(self):
        env = self.start()
        self.scheduler.rows["152"] += "\n" + account(152, "COMPLETED")
        with self.assertRaises(ValueError):
            self.handoff(env)
        self.scheduler.rows["152"] = account(152)
        with self.assertRaises(ValueError):
            self.tick()
        self.assertFalse(self.markers)

    def test_delayed_success_requires_a_positive_record(self):
        self.handoff(self.start())
        del self.scheduler.queue["152"]
        self.scheduler.rows.clear()
        for _ in range(2):
            self.assertEqual(self.tick(), "unresolved")
        self.assertEqual(self.scheduler.releases, ["152"])
        self.scheduler.rows["152"] = account(152, "COMPLETED")
        self.assertEqual(self.tick(), "reconciled")
        self.scheduler.rows.clear()
        with self.assertRaisesRegex(ValueError, "no longer confirmed"):
            self.tick()
        self.assertEqual(self.scheduler.releases, ["152"])

    def test_timeout_and_uncertain_release_never_retry(self):
        self.arm()
        with patch.object(self.scheduler, "release", side_effect=TimeoutError) as release:
            with self.assertRaises(TimeoutError):
                self.tick()
            with self.assertRaises(ValueError):
                self.tick()
            release.assert_called_once()
        self.assertEqual(self.journal()["phase"], "halted")

    def test_lost_submission_reply_has_no_release(self):
        self.request()
        with self.assertRaises(ValueError):
            adapter.confirm(self.work, b"501\n502\n", 0)
        with self.assertRaises(ValueError):
            self.tick()
        self.assertFalse(self.scheduler.releases)

    def test_cannot_release_before_controller_returns(self):
        self.request()
        adapter.confirm(self.work, b"501;local\n", 0)
        with self.assertRaises(ValueError):
            adapter.arm(self.work)
        self.assertFalse(self.scheduler.releases)

    def test_missing_hold_prevents_first_release(self):
        self.arm()
        self.scheduler.queue["9"] = ("PENDING", "Priority")
        with self.assertRaisesRegex(ValueError, "Missing user hold"):
            self.tick()
        self.assertFalse(self.scheduler.releases)

    def test_no_second_slot_or_group_eight(self):
        with self.assertRaises(ValueError):
            self.request(slots=2)
        self.arm()
        with self.assertRaises(ValueError):
            self.tick(8)
        self.assertFalse(self.scheduler.releases)

    def test_guard_rejects_unreleased_task(self):
        self.arm()
        self.tick(152)
        self.scheduler.rows.clear()
        self.scheduler.rows["2"] = account(2)
        with self.assertRaises(ValueError):
            self.handoff(self.launch(2))
        self.assertFalse(self.markers)

    def test_duplicate_start_is_not_a_retry(self):
        env = self.start()
        self.launch()
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.handoff(env)
        self.assertFalse(self.markers)

    def test_contradiction_inside_original_gate_prevents_worker(self):
        self.controller_rows = "501_152|RUNNING|0:0\n501_152|COMPLETED|0:0"
        with self.assertRaisesRegex(ValueError, "Conflicting controller"):
            self.handoff(self.start())
        self.assertIsNotNone(self.cp.load(self.path)["halted"])
        self.assertFalse(self.markers)

    def test_interrupt_before_claim(self):
        env = self.start()
        with patch.object(self.cp, "save", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            self.handoff(env)
        self.assertFalse(self.cp.load(self.path)["active"])
        self.assertEqual(self.journal()["phase"], "halted")
        self.assertFalse(self.markers)

    def test_interrupt_after_claim(self):
        env = self.start()
        save = self.cp.save

        def interrupt(*args):
            save(*args)
            raise InterruptedError

        with patch.object(self.cp, "save", side_effect=interrupt), self.assertRaises(InterruptedError):
            self.handoff(env)
        self.assertEqual(self.cp.load(self.path)["active"], {"152": job(152)})
        self.assertEqual(self.journal()["phase"], "halted")
        self.assertFalse(self.markers)

    def test_equal_size_rewrite_with_restored_mtime(self):
        env = self.start()

        def rewrite(state):
            self.controller.task(SimpleNamespace(slots=1, apply=True))
            target = self.published(152).parent / "synthetic-37"
            before = target.stat()
            target.write_bytes(b"B" * before.st_size)
            os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
            self.assertEqual(before.st_mtime_ns, target.stat().st_mtime_ns)

        with self.assertRaisesRegex(ValueError, "Content mismatch"):
            self.handoff(env, rewrite)
        self.assertEqual(self.journal()["phase"], "halted")
        self.assertEqual(self.scheduler.releases, ["152"])

    def test_replaced_startup_denies_worker(self):
        env = self.start()
        path = Path(env["TMPDIR"]) / "startup.json"
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "preflight"):
            self.handoff(env)
        self.assertFalse(self.markers)

    def test_no_new_attempt_over_an_uncertain_release(self):
        self.arm()
        with adm.decision(self.work) as journal:
            journal.save("release_intent", current="152")
        with self.assertRaises(ValueError):
            adm.reserve()
        with self.assertRaises(ValueError):
            self.tick()
        self.assertFalse(self.scheduler.releases)

    def test_durability_failure_cannot_release(self):
        self.arm()
        replace = adm.replace_record

        def fail_on_intent(path, value):
            if b'"phase": "release_intent"' in sorted((self.work / "events").iterdir())[-1].read_bytes():
                raise OSError("durability failure")
            replace(path, value)

        with patch.object(adm, "replace_record", side_effect=fail_on_intent), self.assertRaises(OSError):
            self.tick()
        self.assertFalse(self.scheduler.releases)
        with self.assertRaises(ValueError):
            self.tick()
        self.assertFalse(self.scheduler.releases)

    def test_lost_journal_suffix_blocks_replay(self):
        self.arm()
        self.tick(152)
        sorted((self.work / "events").iterdir())[-1].unlink()
        with self.assertRaisesRegex(ValueError, "Incomplete admission history"):
            self.tick()
        self.assertEqual(self.scheduler.releases, ["152"])

    def test_changed_settings(self):
        env = self.start()
        path = self.work / "settings.json"
        path.write_bytes(path.read_bytes().replace(b"ocean-core", b"ocean-copy"))
        with self.assertRaisesRegex(ValueError, "Content mismatch"):
            self.handoff(env)
        self.assertFalse(self.markers)

    def test_superseded_plan_before_guard(self):
        env = self.start()
        current = self.cp.load(self.path)
        current["plan"]["token"] = "2" * 32
        self.cp.save(self.path, current)
        with self.assertRaisesRegex(ValueError, "superseded"):
            self.handoff(env)
        self.assertFalse(self.markers)

    def test_consumed_grant_cannot_be_replayed(self):
        env = self.start()
        self.handoff(env)
        with self.assertRaises(ValueError):
            self.handoff(env)
        self.assertEqual(self.markers, [152])
        self.assertEqual(self.journal()["phase"], "halted")

    def test_unexpected_restart_or_requeue(self):
        env = self.start()
        self.scheduler.rows["152"] = account(152, restarts="1")
        with self.assertRaises(ValueError):
            self.handoff(env)
        self.assertFalse(self.markers)

    def test_controller_success_and_nonzero_exit(self):
        self.handoff(self.start())
        del self.scheduler.queue["152"]
        self.scheduler.rows["152"] = account(152, "COMPLETED", "1:0")
        with self.assertRaises(ValueError):
            self.tick()
        self.assertEqual(self.scheduler.releases, ["152"])
        self.assertEqual(self.journal()["phase"], "halted")

    def test_accounting_timeout_after_release(self):
        self.arm()
        self.tick(152)
        with patch.object(self.scheduler, "snapshot", side_effect=TimeoutError), self.assertRaises(TimeoutError):
            self.tick()
        self.assertEqual(self.journal()["phase"], "halted")
        self.assertEqual(self.scheduler.releases, ["152"])

    def test_legacy_sparse_resume_records_array_before_arming(self):
        # Use the original 07 launch logic and its gate. The scheduler boundary
        # returns only a synthetic ID, without starting a subprocess.

        previous = dict(self.initial, array="399", verified=True)
        self.cp.save(self.path, previous)
        manage = self.controller.manage
        manage.launch_lock = lambda: self.cp.exclusive(self.state)
        manage.preflight = lambda selected, slots: self.assertEqual((selected, slots), (GROUPS, 1))

        def simulated(command, **options):
            self.assertEqual(command, self.controller.request(GROUPS, 1))
            with patch.dict(os.environ, options["env"]):
                request = self.request()
            self.assertIn("--hold", request)
            adapter.confirm(self.work, b"501;local\n", 0)
            self.assertIsNone(self.cp.load(self.path)["array"])
            self.assertEqual(self.journal()["phase"], "submitted")
            self.assertFalse(self.scheduler.releases)
            return subprocess.CompletedProcess(command, 0, stdout="501;local\n")

        args = SimpleNamespace(slots=1, apply=True, submit=True, reviewed=True, resume=True)
        with patch.object(subprocess, "run", side_effect=simulated), redirect_stdout(io.StringIO()):
            self.controller.launch(args)
        self.assertEqual(self.cp.load(self.path)["array"], "501")
        adapter.arm(self.work)
        self.assertEqual(self.tick(9), "released")
        self.assertEqual(self.scheduler.releases, ["9"])
        self.assertEqual(self.cp.load(self.path.parent / (self.cp.digest(self.plan) + ".json")), previous)

    def test_lock_contention_and_site_boundary(self):
        with adm.ownership(), self.assertRaises(BlockingIOError):
            self.tick()
        with self.assertRaisesRegex(RuntimeError, "cross-node"):
            adm.Slurm(self.fixture.tools)
        with self.assertRaisesRegex(RuntimeError, "cross-node"):
            adapter.run(None)
        self.assertFalse(self.scheduler.releases)


if __name__ == "__main__":
    unittest.main()
