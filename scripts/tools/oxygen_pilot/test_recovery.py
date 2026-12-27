#!/usr/bin/env python3
# ==============================================================================
#  Regression tests for post-maintenance oxygen recovery
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Exercise accounting conflicts, data integrity and older receipt chains
# ==============================================================================

"""Offline, temporary files only. Run with python3 -B -m unittest test_recovery."""

import io
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import phase5 as p
import phase5_checkpoint as cp
import rebuild as r
import rebuild_products as b
import rebuild_publish as tx
import rebuild_recovery as rec
from test_phase5 import fixture
from test_rebuild import Sandbox


class Accounting(Sandbox):
    def setUp(self):
        super().setUp()
        self.summary = self.base / "summary.json"
        self.summary.write_text("independent summary")
        lines = Path(rec.__file__).with_name(rec.ARCHIVE).read_text().splitlines()
        self.rows = [
            {"job": r.PILOT_JOB, "row": {"percent_saved": float(line.split()[-1])}}
            for line in lines[1:7]
        ]
        self.enterContext(mock.patch.object(rec, "PILOT_SUMMARY", p.sha(self.summary)))
        self.enterContext(
            mock.patch.object(rec, "PILOT_RECEIPTS", cp.digest(self.rows))
        )
        self.control = "1371608|COMPLETED|0:0"
        self.queue = ""
        self.query = self.enterContext(
            mock.patch.object(p, "command", side_effect=self.command)
        )

    def command(self, program, *args):
        return {"sacct": self.control, "squeue": self.queue, "id": "ibrito"}[program]

    def gate(self, raw="", job=r.PILOT_JOB):
        return rec.check_accounting(job, r.PILOT_PIN, raw, self.summary, self.rows)

    def test_live_precedence_and_conflicts(self):
        ok = "1366751|COMPLETED|0:0"
        self.assertEqual(self.gate(ok), "live")
        for raw in (
            None,
            " ",
            "1366751|FAILED|1:0",
            "1366751|RUNNING|0:0",
            "1366751|COMPLETED|1:0",
            ok + "\n" + ok,
            ok + "\n1366751|FAILED|1:0",
        ):
            with self.assertRaises(ValueError):
                self.gate(raw)
        self.query.assert_not_called()

    def test_only_one_archive_and_live_control(self):
        self.assertEqual(self.gate(), "archived")
        with self.assertRaises(ValueError):
            self.gate(job="1368228")
        self.queue = "1366751"
        with self.assertRaises(ValueError):
            self.gate()
        self.queue = ""
        for control in ("", "1371608|RUNNING|0:0", "1371608|FAILED|1:0"):
            self.control = control
            with self.assertRaises(ValueError):
                self.gate()
        self.query.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            rec.accounting(r.PILOT_JOB)
        with self.assertRaises(TimeoutError):
            self.gate()

    def test_archive_summary_and_cases_pinned(self):
        with (
            mock.patch.object(rec, "ARCHIVE_SHA", "changed"),
            self.assertRaises(ValueError),
        ):
            self.gate()
        self.summary.write_text("changed")
        with self.assertRaises(ValueError):
            self.gate()
        self.summary.write_text("independent summary")
        self.rows[3]["row"]["percent_saved"] = 1
        with self.assertRaises(ValueError):
            self.gate()


class Identity(Sandbox):
    def test_strict_stamp_and_absence(self):
        current = [[34, 10, 400, 500], "digest"]
        old = [[11, 10, 400, 500], "digest"]
        self.assertTrue(tx.same_stamp(current, old))
        self.assertTrue(tx.same_stamp(None, None))
        for changed in (
            None,
            [old[0], "changed"],
            [[11, 9, 400, 500], "digest"],
            [[11, 10, 399, 500], "digest"],
            [[11, 10, 400, 499], "digest"],
        ):
            self.assertFalse(tx.same_stamp(current, changed))
        self.assertFalse(tx.same_snapshot({"x": None}, {}))

    def test_checkpoint_requires_content_identity_and_ctime(self):
        path = cp.private_dir(self.state / "fine") / "file.nc"
        path.write_bytes(b"oxygen")
        stamp = cp.fingerprint(path)
        check = mock.Mock()

        def resume(expected):
            row = {
                "context": cp.digest("context"),
                "outputs": {"fine": [path.name, expected]},
                "metrics": {},
            }
            cp.save(self.state / "addition.json", row)
            stages = rec.Recovery().stages(self.state, "context", check, lambda: None)
            stages.step("addition", ["fine"], self.fail)
            self.assertEqual(stages.files["fine"][1], stamp)
            stages.verify()

        foreign = rec.bind(stamp, 99)
        resume(foreign)
        check.assert_called_once()
        for field in (1, 2, 3, 4):
            changed = rec.bind(stamp, 99)
            changed[0][field] += 1
            with self.assertRaisesRegex(ValueError, "Damaged"):
                resume(changed)
        with self.assertRaisesRegex(ValueError, "Damaged"):
            resume([foreign[0], "wrong"])
        path.write_bytes(b"oxygEn")
        with self.assertRaisesRegex(ValueError, "Damaged"):
            resume([cp.signature(path), stamp[1]])

    def test_orphaned_receipts_fail_closed(self):
        def inspect():
            return rec.original_group(
                self.state, 8, b.GROUPS[8], "new", b.SHAPES, p.SB5
            )

        self.assertIsNone(inspect())
        cp.save(self.state / "validated.json", {"code": rec.REFERENCE_PIN})
        with self.assertRaisesRegex(ValueError, "Missing intent"):
            inspect()
        cp.save(self.state / "intent.json", {"context": "new"})
        with self.assertRaisesRegex(ValueError, "lost its intent"):
            inspect()

    def test_missing_legacy_stage_never_recomputed(self):
        old = ({"before": {"one": [[3, 2, 1, 0], "hash"]}}, {})
        stage = rec.Recovery(old).stages(self.state, "old", self.fail, lambda: None)
        with self.assertRaisesRegex(ValueError, "Missing original"):
            stage.step("addition", ["fine"], self.fail)


class Legacy(Sandbox):
    def test_old_chain_on_a_different_device(self):
        """Real five-model tiny products. Generate old digests with the original Stages."""
        root = self.base / "SB5"
        state = self.base / ".oxygen-rebuild/group-008"
        state.mkdir(mode=0o700, parents=True)
        bundle = self.base / "bundle"
        with redirect_stdout(io.StringIO()):
            r.package(bundle)
        group = b.GROUPS[8]
        scratch = cp.private_dir(self.base / "scratch")
        shapes = {
            k: (1, 3, n, n)
            for k, n in {"native": 3, "quarter": 3, "fine": 11, "coarse": 3}.items()
        }
        inputs = set()
        for model in b.MODELS:
            inputs.update(fixture(root, (model, *group)).values())
        paths = b.targets(root, group)
        dest = next(iter(paths.values()))
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"old")

        def inventory():
            return {
                "inputs": {str(f): [p.identity(f)] for f in inputs},
                "input_sha256": {str(f): p.sha(f) for f in inputs},
                "files": p.fingerprints(bundle),
            }

        self.enterContext(mock.patch.object(Path, "home", return_value=self.base))
        self.enterContext(mock.patch.object(p, "SB5", root))
        # The test bundle contains the same scientific files on both runs.
        self.enterContext(
            mock.patch.object(rec, "OLD_PHASE5", p.sha(bundle / "phase5.py"))
        )
        context = cp.digest([rec.REFERENCE_PIN, 8, group, shapes, str(root)])
        work = cp.workspace(state, scratch, "1368228", context)
        logs = cp.private_dir(self.base / "logs")
        old = SimpleNamespace(stages=cp.Stages, dependency=lambda path, stamp: stamp)
        native_signature = cp.signature

        def old_node(path):
            signature = native_signature(path)
            if path.is_relative_to(root):
                signature[0] += 20
            if path.is_relative_to(scratch):
                signature[0] += 33
            return signature

        with mock.patch.object(cp, "signature", side_effect=old_node):
            saved = inventory()
            cp.save(
                state / "intent.json",
                {"context": context, "inputs": saved, "before": tx.snapshot(paths)},
            )
            files, report = r.compute(
                group,
                bundle,
                work,
                logs,
                root,
                saved["input_sha256"],
                shapes,
                lambda: None,
                context,
                old,
            )
            report.update(
                group=group,
                job="1368228",
                code=rec.REFERENCE_PIN,
                outputs={k: item[1][1] for k, item in files.items()},
            )
            cp.save(state / "validated.json", report)

        pinned = {n: p.sha(state / n) for n in rec.ORIGINAL}
        self.enterContext(mock.patch.object(rec, "ORIGINAL", pinned))
        self.enterContext(
            mock.patch.object(p, "worker", side_effect=AssertionError("recomputation"))
        )

        def promote():
            r.run_group(
                8,
                bundle,
                root,
                scratch,
                state,
                "100",
                cp.digest(r.code(bundle)),
                inventory,
                shapes,
                apply=True,
            )

        with (
            mock.patch.dict(pinned, {"intent.json": "wrong"}),
            self.assertRaises(ValueError),
        ):
            promote()
        self.assertEqual(dest.read_bytes(), b"old")
        self.assertFalse((state / "published.json").exists())
        with mock.patch.object(b, "validate_group", wraps=b.validate_group) as validate:
            promote()
            self.assertEqual(validate.call_count, 2)
        self.assertEqual(p.sha(state / "validated.json"), pinned["validated.json"])
        receipt = cp.load(state / "published.json")
        self.assertEqual(receipt["report"]["outputs"], report["outputs"])
        self.assertEqual(tx.snapshot(paths), receipt["published"])
        self.assertEqual(len(receipt["published"]), 38)
        self.assertFalse(work.exists())
        promote()
