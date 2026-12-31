#!/usr/bin/env python3
# ==============================================================================
#  Exercise pre-existing oxygen array history in a disposable home
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. All approvals and observations are synthetic.
#
#  python3 -IB scripts/tools/test_oxygen_reconciliation.py -v
#  Set local kit and launcher paths as described in docs/oxygen_admission.md.
#  Child processes are forbidden. Only temporary control files and tiny
#  products under the isolated fixture are written.
# ==============================================================================

"""Exercise the ordering that the original sparse resume simulation missed."""

from contextlib import ExitStack, redirect_stdout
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
import test_oxygen_admission as original
from test_oxygen_admission import adm, adapter, baseline, fixtures, GROUPS, NODE
import oxygen_reconciliation as rec


# ==============================================================================
#  1. Construct prior state without reserving a new attempt
# ==============================================================================

class Restart(unittest.TestCase):
    published = original.Admission.published
    pinned_controller = original.Admission.pinned_controller
    command = original.Admission.command
    journal = original.Admission.journal

    @classmethod
    def setUpClass(cls):
        baseline.offline_only([])
        cls.verified = baseline.baseline()
        cls.launchers = Path(fixtures.SCRIPTS).resolve() / "slurm_v3"

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(subprocess, "Popen", side_effect=AssertionError("External call")))
        self.base = adapter.reference()
        stack.enter_context(patch.multiple(fixtures, adapter=self.base, SCRIPTS=self.launchers))
        self.fixture = f = fixtures.Integration()
        stack.callback(f.doCleanups)
        f.setUp()
        self.assertEqual(Path.home(), f.home)
        os.chdir(f.root)
        self.state = f.home / adm.STATE
        self.path = self.state / "remaining/current.json"
        self.path.parent.mkdir(parents=True)
        (self.path.parent / "gate.lock").touch()
        (self.state / "submission").mkdir()
        (self.state / "submission/pilot.lock").touch()
        self.cp = self.verified.cp
        self.controller = self.pinned_controller()
        self.controller.manage.launch_lock = lambda: self.cp.exclusive(self.state / "submission")
        self.controller.manage.preflight = lambda selected, slots: self.assertEqual(slots, 1)
        self.scheduler = original.Scheduler()
        self.products = rec.catalogue(self.base)
        self.products.p.SB5 = f.home / "outputs"
        stack.enter_context(patch.object(rec, "catalogue", return_value=self.products))
        self.review = rec.Review(self.base, self, "local", [NODE])
        self.queue = ""
        self.legacy()

    def marker(self, args):
        self.assertEqual(self.journal()["phase"], "claimed")
        self.publish(args.index, original.job(args.index))

    def publish(self, i, job):
        path = self.published(i)
        if path.exists():
            return fixtures.sha(path)
        path.parent.mkdir()
        group = self.products.GROUPS[i]
        targets = self.products.targets(self.products.p.SB5, group)
        for target in targets.values():
            self.assertIn(self.fixture.home, target.parents)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"AA")
        # The publisher drops ctime from the checkpoint fingerprint.
        stamps = {k: [self.cp.signature(p)[:4], fixtures.sha(p)] for k, p in targets.items()}
        report = dict(code=rec.REFERENCE if i == 8 else self.base.WORKER, group=group, job=job,
                      outputs={k: v[1] for k, v in stamps.items()})
        self.cp.save(path, dict(report=report, targets={k: str(v) for k, v in targets.items()},
                                published=stamps))
        return fixtures.sha(path)

    def legacy(self, groups=None):
        if groups is None:
            groups = sorted(rec.GROUPS)
        prior = {str(i): self.publish(i, str(2000 + i)) for i in sorted(rec.GROUPS - set(groups))}
        self.plan = dict(groups=groups, slots=1, token="c" * 32, prior=prior, capacity_reviewed=False,
                         recheck=[], reference=self.publish(8, "2008"), kit=self.base.INVENTORY,
                         worker=self.base.WORKER)
        self.old = dict(plan=self.plan, array="399", active={}, finished={}, verified=True, halted=None)
        self.cp.save(self.path, self.old)
        self.rows = {i: f"399_{i}|{900 + i}|CANCELLED|0:0|local|{NODE}|0|o2-rebuild|grit_nodes"
                     for i in groups}
        self.rows[2] = self.rows[2].replace("CANCELLED|0:0", "FAILED|1:0")

    def snapshot(self, array):
        if array == "399":
            return self.queue, "\n".join(self.rows.values())
        return self.scheduler.snapshot(array)

    def synthetic_approval(self, name="fixture-only", action="approve-one-07-restart"):
        closure = self.review.inspect()
        self.approval = self.fixture.home / name
        self.pin = adm.create(self.approval, adm.encode(dict(
            operator="synthetic-reviewer", action=action, closure_sha256=rec.digest(closure))), 0o400)
        return closure

    def reserve(self):
        return adm.reserve(restart=self.review, approval=self.approval, approval_sha256=self.pin)

    def handoff(self, groups, *, mutate=None, array="501"):
        f = self.fixture
        os.chdir(f.root)
        for filename in adm.LAUNCHERS:
            shutil.copyfile(f.scripts / filename, self.work / filename)

        def simulated(command, **kw):
            self.assertEqual(command, self.controller.request(groups, 1))
            if mutate:
                mutate()
            with patch.dict(os.environ, kw["env"]):
                request = adapter.prepare_request(self.work, self.base, command[1:], [],
                                                  [NODE, "test2.test"], [NODE], "local", f.tools,
                                                  scheduler=self)
            self.assertIn("--hold", request)
            self.assertEqual(request[request.index("--array") + 1], ",".join(map(str, groups)) + "%1")
            self.assertEqual(self.journal()["groups"], groups)
            adapter.confirm(self.work, f"{array};local\n".encode(), 0)
            self.assertIsNone(self.cp.load(self.path)["array"])
            return subprocess.CompletedProcess(command, 0, stdout=f"{array};local\n")

        args = SimpleNamespace(slots=1, apply=True, submit=True, reviewed=True, resume=True)
        with patch.object(subprocess, "run", side_effect=simulated), redirect_stdout(io.StringIO()):
            self.controller.launch(args)
        adapter.arm(self.work)
        self.assertFalse(self.scheduler.releases)


# ==============================================================================
#  2. Inspect every boundary at which an earlier attempt could be lost
# ==============================================================================

    def test_sparse_restart_then_interrupted_supervised_retry(self):
        self.legacy(GROUPS)
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            adm.reserve()
        closure = self.synthetic_approval()
        self.assertEqual(closure["next_plan"]["groups"], GROUPS)
        self.work = self.reserve()
        self.assertEqual(self.path.read_bytes(), before)
        self.handoff(GROUPS)
        self.assertEqual((self.path.parent / (rec.digest(self.plan) + ".json")).read_bytes(), before)
        self.assertNotEqual(self.cp.load(self.path)["plan"]["token"], self.plan["token"])
        self.assertEqual(adm.tick(self.work, self.scheduler, 152), "released")
        self.scheduler.queue.clear()
        self.scheduler.rows = {str(i): original.account(i, "CANCELLED") for i in GROUPS}
        self.scheduler.rows["152"] = original.account(152, "FAILED", "1:0")
        with self.assertRaises(ValueError):
            adm.tick(self.work, self.scheduler)
        self.assertEqual(self.journal()["phase"], "halted")
        tip = adm.Journal(self.work).head
        with self.assertRaises(ValueError):
            self.reserve()
        closed = self.synthetic_approval("second-fixture")
        self.assertEqual(closed["owner"], self.work.name)
        second = self.reserve()
        self.assertNotEqual(self.work, second)
        self.assertEqual(adm.Journal(self.work).head, tip)
        self.assertEqual(self.journal()["phase"], "halted")
        with self.assertRaises(ValueError):
            adm.tick(self.work, self.scheduler)
        self.assertEqual(self.scheduler.releases, ["152"])

    def test_explicit_single_use(self):
        with self.assertRaises(ValueError):
            adm.reserve(restart=self.review)
        self.synthetic_approval("wrong-action", action="review-only")
        with self.assertRaises(ValueError):
            self.reserve()
        self.synthetic_approval()
        with self.assertRaises(ValueError):
            adm.reserve(restart=self.review, approval=self.approval, approval_sha256="0" * 64)
        work = self.reserve()
        with self.assertRaises(ValueError):
            self.reserve()
        self.assertEqual(adm.read(adm.registry() / "active.json"), adm.encode(work.name))
        self.assertEqual(len(list(adm.registry().glob("restart-*"))), 1)

    def test_history_changes_after_verification(self):
        self.synthetic_approval()
        row = self.rows[2]
        for value in ("", row + "\n" + row, row.replace("FAILED", "RUNNING"),
                      row.replace("FAILED|1:0", "COMPLETED|0:0"), row.replace("902", "1234"),
                      row.replace("|0|o2", "|1|o2"), row.replace("local", "other"),
                      row.replace("399_2", "399_8"), row.replace("FAILED", "TIMEOUT")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.rows[2] = value
                self.reserve()
        self.rows[2] = row
        self.queue = "399|2|PENDING|JobHeldUser|None|o2-rebuild|grit_nodes"
        with self.assertRaises(ValueError):
            self.reserve()
        self.queue = ""
        with patch.object(self, "snapshot", side_effect=TimeoutError), self.assertRaises(TimeoutError):
            self.reserve()
        self.assertFalse((adm.registry() / "active.json").exists())

    def test_prior_success_removed_from_pending(self):
        self.old["finished"]["152"] = self.publish(152, "1052")
        self.rows[152] = self.rows[152].replace("CANCELLED", "COMPLETED")
        self.cp.save(self.path, self.old)
        closure = self.synthetic_approval()
        self.assertEqual(closure["next_plan"]["groups"], sorted(rec.GROUPS - {152}))
        self.work = self.reserve()
        self.handoff(closure["next_plan"]["groups"])
        self.assertEqual(self.cp.load(self.path)["plan"]["prior"], self.old["finished"])

    def test_unverified_rechecks(self):
        self.legacy(sorted(rec.GROUPS - {9}))
        self.old["verified"] = False
        self.plan["recheck"] = [9]
        self.cp.save(self.path, self.old)
        closure = self.synthetic_approval()
        self.assertEqual(closure["next_plan"]["recheck"], [9])
        self.work = self.reserve()
        self.handoff(self.plan["groups"])
        self.assertEqual(self.cp.load(self.path)["plan"]["recheck"], [9])

    def test_active_unknown_or_inconsistent_controller(self):
        self.synthetic_approval()
        for change in (dict(active={"2": "902"}), dict(halted={"index": 2, "job": "902"}),
                       dict(array=None), dict(finished={"2": "a" * 64}),
                       dict(plan=dict(self.plan, worker="0" * 64)),
                       dict(plan=dict(self.plan, token="b" * 32))):
            self.cp.save(self.path, dict(self.old, **change))
            with self.subTest(change=list(change)), self.assertRaises(ValueError):
                self.reserve()
        self.assertFalse((adm.registry() / "active.json").exists())

    def test_conflicting_archive(self):
        self.synthetic_approval()
        self.cp.save(self.path.parent / (rec.digest(self.plan) + ".json"), self.old)
        with self.assertRaises(ValueError):
            self.reserve()

    def test_damaged_owner_is_not_legacy(self):
        self.synthetic_approval()
        adm.create(adm.registry() / "active.json", b"null")
        with self.assertRaisesRegex(ValueError, "Invalid admission owner"):
            self.reserve()

    def test_divergent_archives(self):
        self.legacy(sorted(rec.GROUPS - {9, 152}))
        for i in (9, 152):
            previous = dict(self.plan, groups=sorted(rec.GROUPS - {i}),
                            prior={str(i): self.plan["prior"][str(i)]}, token=f"{i:032x}")
            self.cp.save(self.path.parent / (rec.digest(previous) + ".json"),
                         dict(self.old, plan=previous, array=str(400 + i)))

        def snapshot(array):
            i = int(array) - 400
            groups = rec.GROUPS - ({i} if i >= 0 else {9, 152})
            return "", "\n".join(f"{array}_{j}|{900 + j}|CANCELLED|0:0|local|{NODE}|0|o2-rebuild|grit_nodes"
                                 for j in sorted(groups))

        with patch.object(self, "snapshot", side_effect=snapshot), \
                self.assertRaisesRegex(ValueError, "Conflicting publication histories"):
            self.review.inspect()

    def test_checkpoint_or_dirty_group(self):
        self.synthetic_approval()
        for i, name in ((8, "workspace.json"), (2, "publishing.json"), (9, "validated.json")):
            path = self.published(i).parent / name
            path.parent.mkdir(exist_ok=True)
            self.cp.save(path, {"retained": True})
            with self.assertRaises(ValueError):
                self.reserve()
            self.assertEqual(self.cp.load(path), {"retained": True})
            path.unlink()

    def test_equal_size_and_mtime_rewrite(self):
        self.synthetic_approval()
        targets = self.cp.load(self.published(8))["targets"]
        target = Path(list(targets.values())[-1])
        before = target.stat()
        target.write_bytes(b"BB")
        os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, "Content mismatch"):
            self.reserve()

    def test_changed_receipt(self):
        self.synthetic_approval()
        self.cp.save(self.published(8), dict(self.cp.load(self.published(8)), amended=True))
        with self.assertRaisesRegex(ValueError, "Content mismatch"):
            self.reserve()

    def test_contended_locks(self):
        self.synthetic_approval()
        directory = self.path.parent / "task-2"
        directory.mkdir()
        (directory / "pilot.lock").touch()
        for path in (self.state / "submission/pilot.lock", self.path.parent / "gate.lock",
                     directory / "pilot.lock", adm.registry() / "owner.lock"):
            with rec.locked_file(path), self.assertRaises(BlockingIOError):
                self.reserve()
        self.assertFalse((adm.registry() / "active.json").exists())

    def test_crash_after_consumption(self):
        self.synthetic_approval()
        with patch.object(adm, "begin", side_effect=OSError), self.assertRaises(OSError):
            self.reserve()
        with self.assertRaises(ValueError):
            self.reserve()
        with self.assertRaises(ValueError):
            adm.reserve()
        self.assertFalse((adm.registry() / "active.json").exists())

    def test_torn_record_and_replay(self):
        self.synthetic_approval()
        self.work = self.reserve()
        record = rec.link_path(rec.digest(self.plan))
        self.assertEqual(record.stat().st_mode & 0o777, 0o400)
        record.chmod(0o600)
        record.write_bytes(record.read_bytes()[:-1])
        with self.assertRaises(ValueError):
            self.reserve()
        with self.assertRaisesRegex(ValueError, "Content mismatch"):
            with adm.decision(self.work):
                self.fail("Damaged record accepted")

    def test_reused_array_id(self):
        self.synthetic_approval()
        self.work = self.reserve()
        with self.assertRaisesRegex(ValueError, "Reused array"):
            self.handoff(self.plan["groups"], array="399")
        self.assertEqual(self.journal()["phase"], "halted")

    def test_changed_after_reservation(self):
        self.synthetic_approval()
        self.work = self.reserve()
        with self.assertRaisesRegex(ValueError, "queued"):
            self.handoff(self.plan["groups"], mutate=lambda: setattr(self, "queue", "active"))
        self.assertEqual(self.journal()["phase"], "halted")
        self.assertFalse(self.scheduler.releases)

    def test_fresh_token_required(self):
        self.synthetic_approval()
        self.work = self.reserve()
        with patch.object(self.controller.uuid, "uuid4", return_value=SimpleNamespace(hex=self.plan["token"])):
            with self.assertRaisesRegex(ValueError, "reused token"):
                self.handoff(self.plan["groups"])
        self.assertEqual(self.journal()["phase"], "halted")


if __name__ == "__main__":
    unittest.main()
