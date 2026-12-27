#!/usr/bin/env python3
# ==============================================================================
#  Offline regression tests for one-shot oxygen submission and recovery
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Exercise the launch and admission checks with no network or scheduler
#    - Use temporary local receipts and tiny files for publication checks
#
#  Usage
#    python3 -B scripts/tools/oxygen_pilot/operations/test_remaining.py -v
# ==============================================================================

import argparse
from contextlib import redirect_stdout
import csv
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import common as c
import manage
import remaining as run


class Campaign(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700)
        self.record = self.state / "remaining/current.json"
        self.args = argparse.Namespace(
            apply=True, reviewed=True, submit=True, slots=2, resume=False, capacity_reviewed=False
        )
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(patch.dict(os.environ))
        self.enterContext(patch.object(c, "STATE", self.state))
        self.enterContext(patch.object(manage, "STATE", self.state))
        self.enterContext(patch.object(c, "ROOT", self.root))
        self.enterContext(patch.object(c, "HERE", self.root))
        self.enterContext(patch.object(manage, "HERE", self.root))
        self.enterContext(patch.object(c.p, "SB5", self.root / "SB5"))
        self.submit = self.enterContext(patch("subprocess.run"))
        self.submit.return_value.stdout = "420;cluster\n"
        self.health = self.enterContext(patch.object(manage, "health", return_value=""))
        self.storage = self.enterContext(patch.object(manage, "check_storage"))
        self.system = self.enterContext(patch.object(c.p, "command", side_effect=self.command))
        self.host = "hpc-01"
        self.accounting = "420_1|RUNNING|0:0"
        self.worker = self.enterContext(
            patch.object(c.r, "run", side_effect=lambda args: self.publish(args.index))
        )
        self.manifest = self.root / "OPS_SHA256SUMS"
        self.manifest.write_text("kit")
        self.enterContext(patch.object(c.p, "inputs", side_effect=self.inputs))
        (self.root / "trial").mkdir()
        for grid in c.b.GRIDS:
            with (self.root / "trial" / f"coverage-{grid}.csv").open("w") as f:
                writer = csv.writer(f)
                writer.writerow(["depth_m", "wet", "n0", "n1", "n2", "n3", "n4", "n5"])
                writer.writerows([i, 2, 0, 0, 0, 0, 0, 2] for i in range(50))
        self.publish(8)

    def command(self, program, *args):
        return {"sacct": self.accounting, "hostname": self.host, "sha256sum": ""}[program]

    def inputs(self, case, sb5=None):
        if sb5 is None:
            return {"input": self.manifest}
        return {"future": sb5 / "r1" / "ssp" / "o2" / "clim" / "test.nc"}

    def publish(self, i):
        folder = c.folder(i)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        paths = c.b.targets(c.p.SB5, c.b.GROUPS[i])
        stamps = {}
        for key, path in paths.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(key)
            stamps[key] = c.cp.fingerprint(path)
        rows = [dict(depth=j, wet=2, counts=[0, 0, 0, 0, 0, 2]) for j in range(50)]
        report = dict(
            group=c.b.GROUPS[i],
            code=c.PIN,
            job="421",
            outputs={k: v[1] for k, v in stamps.items()},
            coverage={g: rows for g in c.b.GRIDS},
        )
        c.cp.save(
            folder / "published.json",
            dict(report=report, targets={k: str(v) for k, v in paths.items()}, published=stamps),
        )

    def task(self, i, **override):
        state = c.cp.load(self.record)
        env = dict(
            SLURM_ARRAY_TASK_ID=str(i),
            SLURM_JOB_ID="421",
            SLURM_ARRAY_JOB_ID="420",
            SLURM_JOB_PARTITION="grit_nodes",
            SLURM_MEM_PER_NODE="524288",
            SLURM_CPUS_PER_TASK="2",
            SLURM_SUBMIT_DIR=str(self.root),
            SLURM_ARRAY_TASK_COUNT=str(len(state["plan"]["groups"])),
            O2_BUNDLE_SHA256=c.PIN,
            O2_PLAN_SHA256=c.cp.digest(state["plan"]),
        )
        with patch.dict(os.environ, {**env, **override}):
            run.task(self.args)

    def test_preview_and_approval(self):
        self.args.submit = False
        run.launch(self.args)
        self.assertFalse(self.record.parent.exists())
        self.health.assert_not_called()
        self.args.submit = True
        for field in ("apply", "reviewed"):
            with patch.object(self.args, field, False), self.assertRaises(ValueError):
                run.launch(self.args)
        self.submit.assert_not_called()

    def test_exact_plan_and_one_submission(self):
        run.launch(self.args)
        self.submit.assert_called_once()
        cmd = self.submit.call_args.args[0]
        self.assertIn("--array=0-7,9-152%2", cmd)
        state = c.cp.load(self.record)
        self.assertEqual(state["array"], "420")
        self.assertEqual(state["plan"]["groups"], [*range(8), *range(9, 153)])
        self.assertEqual(
            self.submit.call_args.kwargs["env"]["O2_PLAN_SHA256"], c.cp.digest(state["plan"])
        )
        self.assertIn("--array=1,3-4%1", run.request([1, 3, 4], 1))
        self.assertIn("--array=152%1", run.request([152], 1))
        for groups, slots in (([0], 5), ([8], 1), ([], 2), ([153], 1), ([1, 1], 1)):
            with self.assertRaises(ValueError):
                run.request(groups, slots)
        with self.assertRaises(ValueError):
            run.launch(self.args)
        self.submit.assert_called_once()

    def test_original_reference_only_after_publication(self):
        for i in (8, 1):
            if i != 8:
                self.publish(i)
            path = c.folder(i) / "published.json"
            saved = c.cp.load(path)
            saved["report"]["code"] = c.REFERENCE_PIN
            c.cp.save(path, saved)
            if i == 8:
                run.launch(self.args)
                self.task(0)
                self.worker.assert_called_once()
                c.cp.save(c.folder(i) / "validated.json", saved["report"])
                with self.assertRaises(ValueError):
                    c.receipt(i, False)
            else:
                with self.assertRaisesRegex(ValueError, "Wrong group or bundle"):
                    run.published(i)

    def test_reviewed_four_slot_array(self):
        for slots in (3, 4):
            self.args.slots = slots
            self.assertIn(f"--array=0-7,9-152%{slots}", run.request(list(run.GROUPS), slots))
            with self.assertRaisesRegex(ValueError, "capacity-reviewed"):
                run.launch(self.args)
        self.submit.assert_not_called()
        self.args.capacity_reviewed = True
        run.launch(self.args)
        self.submit.assert_called_once()
        self.assertIn("--array=0-7,9-152%4", self.submit.call_args.args[0])
        self.health.assert_called_once_with(4)

        def overlap(args):
            self.assertTrue(args.capacity_reviewed)
            if args.index < 3:
                self.task(args.index + 1)
            else:
                with self.assertRaisesRegex(ValueError, "Too many active"):
                    self.task(4)
            self.publish(args.index)

        self.worker.side_effect = overlap
        self.task(0)
        state = c.cp.load(self.record)
        self.assertEqual(set(state["finished"]), {"0", "1", "2", "3"})
        self.assertEqual(state["halted"]["index"], 4)
        self.assertEqual(self.worker.call_count, 4)
        self.assertEqual([call.args for call in self.storage.call_args_list], [(4,)] * 4)

    def test_recovery_of_four_retained_groups(self):
        for i in range(4):
            c.folder(i).mkdir()
            (c.folder(i) / "workspace.json").touch()
        manage.preflight([2], 1)
        with self.assertRaisesRegex(ValueError, "Resume retained"):
            manage.preflight([5], 1)
        with self.assertRaisesRegex(ValueError, "Resume retained"):
            manage.preflight([2, 3], 2)

    def test_missing_accounting_blocks_admission(self):
        run.launch(self.args)
        self.accounting = ""
        with self.assertRaisesRegex(ValueError, "No accounting records"):
            self.task(0)
        self.worker.assert_not_called()

    def test_validation_alone_cannot_launch(self):
        (c.folder(8) / "published.json").rename(c.folder(8) / "validated.json")
        with self.assertRaises(FileNotFoundError):
            run.launch(self.args)
        self.submit.assert_not_called()

    def test_active_array_missing_inputs_or_bad_coverage(self):
        with (
            patch.object(manage, "health", return_value="99|o2-rebuild|RUNNING|node"),
            self.assertRaises(ValueError),
        ):
            run.launch(self.args)
        with patch.object(self, "manifest", self.root / "absent"), self.assertRaises(ValueError):
            run.launch(self.args)
        f = c.folder(8) / "published.json"
        receipt = c.cp.load(f)
        receipt["report"]["coverage"]["0p05"][0]["counts"] = [0, 0, 0, 0, 1, 1]
        c.cp.save(f, receipt)
        with self.assertRaises(ValueError):
            run.launch(self.args)
        self.submit.assert_not_called()

    def test_uncertain_response(self):
        self.submit.return_value.stdout = "invalid reply"
        with self.assertRaises(ValueError):
            run.launch(self.args)
        self.assertIsNone(c.cp.load(self.record)["array"])
        with self.assertRaises(ValueError):
            run.launch(self.args)
        self.submit.assert_called_once()

    def test_out_of_order_completion_and_resume(self):
        run.launch(self.args)
        with patch.object(manage, "audit", wraps=manage.audit) as audit:
            self.task(152)
            self.task(3)
            self.assertEqual([x.args[0] for x in audit.call_args_list], [[8], [152], [3]])
        self.assertEqual(self.worker.call_count, 2)
        self.assertTrue(all(call.args[0].apply for call in self.worker.call_args_list))
        with self.assertRaises(ValueError):
            self.task(3)
        self.args.resume = True
        run.launch(self.args)
        self.assertIn("--array=0-2,4-7,9-151%2", self.submit.call_args.args[0])
        self.assertEqual(len(c.cp.load(self.record)["plan"]["groups"]), 150)
        (c.folder(3) / "published.json").unlink()
        with self.assertRaises(ValueError):
            run.launch(self.args)

    def test_wrong_job_plan_or_node(self):
        run.launch(self.args)
        for update in (
            dict(SLURM_ARRAY_JOB_ID="12"),
            dict(O2_PLAN_SHA256="x"),
            dict(SLURM_ARRAY_TASK_COUNT="1"),
            dict(O2_BUNDLE_SHA256="x"),
        ):
            with self.assertRaises(ValueError):
                self.task(1, **update)
        with self.assertRaises(ValueError):
            self.task(8)
        self.host = "hpc-11"
        with self.assertRaises(ValueError):
            self.task(0)
        self.worker.assert_not_called()

    def damage(self, index):
        # Keep the file identity, size and mtime unchanged to exercise the hash.
        path = next(iter(c.b.targets(c.p.SB5, c.b.GROUPS[index]).values()))
        info = path.stat()
        path.write_bytes(b"x" * info.st_size)
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))

    def test_no_competing_launcher(self):
        with manage.launch_lock(), self.assertRaises(BlockingIOError):
            run.launch(self.args)
        self.submit.assert_not_called()

    def test_manifest_failure(self):
        run.launch(self.args)
        self.manifest.write_text("changed")
        with self.assertRaisesRegex(ValueError, "Kit changed"):
            self.task(0)
        self.worker.assert_not_called()

    def test_progress_and_storage_failure(self):
        run.launch(self.args)
        self.storage.side_effect = OSError("mount unavailable")
        with self.assertRaises(OSError):
            self.task(0)
        with redirect_stdout(io.StringIO()) as output:
            manage.progress(False, 1)
        self.assertIn("[STOP ]", output.getvalue())
        self.assertIn("[ARRAY] 420 slots 2", output.getvalue())
        self.worker.assert_not_called()

    def test_changed_reference_stops_before_worker(self):
        run.launch(self.args)
        self.damage(8)
        with self.assertRaisesRegex(ValueError, "Changed output"):
            self.task(0)
        self.assertEqual(c.cp.load(self.record)["halted"]["index"], 0)
        with self.assertRaisesRegex(ValueError, "stopped"):
            self.task(1)
        self.worker.assert_not_called()

    def test_worker_failure_blocks_next_admission(self):
        run.launch(self.args)
        self.worker.side_effect = OSError("read error")
        with self.assertRaises(OSError):
            self.task(0)
        with self.assertRaisesRegex(ValueError, "stopped"):
            self.task(1)
        self.worker.assert_called_once()
        self.submit.assert_called_once()

    def test_accounting_before_python_start(self):
        run.launch(self.args)
        self.accounting = "420_1|NODE_FAIL|1:0"
        with self.assertRaisesRegex(ValueError, "NODE_FAIL"):
            self.task(2)
        self.worker.assert_not_called()

    def test_live_second_slot_and_excess(self):
        run.launch(self.args)

        # Simulate overlapping allocations with independent file descriptors.
        def overlap(args):
            if args.index == 0:
                self.task(1)
            if args.index == 1:
                with self.assertRaisesRegex(ValueError, "Too many active"):
                    self.task(2)
            self.publish(args.index)

        self.worker.side_effect = overlap
        self.task(0)
        state = c.cp.load(self.record)
        self.assertEqual(state["halted"]["index"], 2)
        self.assertEqual(set(state["finished"]), {"0", "1"})
        self.assertEqual(self.worker.call_count, 2)

    def test_complete_array(self):
        run.launch(self.args)
        for i in reversed(run.GROUPS):
            self.task(i)
        state = c.cp.load(self.record)
        self.assertEqual(len(state["finished"]), 152)
        self.assertFalse(state["active"])
        self.assertIsNone(state["halted"])
        run.launch(self.args)
        self.submit.assert_called_once()
        self.assertEqual(self.worker.call_count, 152)

    def test_orphan_claim(self):
        run.launch(self.args)
        state = c.cp.load(self.record)
        state["active"]["1"] = "422"
        c.cp.save(self.record, state)
        with self.assertRaisesRegex(RuntimeError, "Interrupted"):
            self.task(2)
        self.worker.assert_not_called()

    def test_dirty_groups_require_isolated_recovery(self):
        for name in ("publishing.json", "workspace.json", "validated.json", "intent.json"):
            c.folder(5).mkdir(exist_ok=True)
            path = c.folder(5) / name
            path.touch()
            with self.assertRaises(ValueError):
                run.launch(self.args)
            path.unlink()
        self.submit.assert_not_called()

    def test_published_but_interrupted_rechecked_on_resume(self):
        run.launch(self.args)

        def interrupt(args):
            self.publish(args.index)
            raise OSError("interrupted after publication")

        self.worker.side_effect = interrupt
        with self.assertRaises(OSError):
            self.task(0)
        self.args.resume = True
        run.launch(self.args)
        self.assertEqual(c.cp.load(self.record)["plan"]["recheck"], [0])
        self.damage(0)
        with self.assertRaisesRegex(ValueError, "Changed output"):
            self.task(2)
        self.worker.assert_called_once()


if __name__ == "__main__":
    unittest.main()
