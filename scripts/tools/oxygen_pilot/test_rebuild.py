#!/usr/bin/env python3
# ==============================================================================
#  Offline regression tests for the production oxygen rebuild
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Check the complete plan, resource limits and pilot receipts
#    - Exercise interruptions, checksum failures and rollback
#    - Process small five-model cases on both grids with real CDO
#
#  Local usage
#    cd scripts/tools/oxygen_pilot
#    python3 -B -m unittest -v test_rebuild
#
#  All test products and checkpoints use temporary directories.
# ==============================================================================

"""Local oxygen rebuild tests. All writes are confined to temporary directories."""

import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import netCDF4 as nc
import numpy as np

import phase5 as p
import phase5_checkpoint as cp
import rebuild as r
import rebuild_products as b
import rebuild_publish as tx
from test_phase5 import fixture


# ==============================================================================
# Isolated test directories
# ==============================================================================
class Sandbox(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.state = cp.private_dir(self.base / "state")


# ==============================================================================
# Replacement, interruption and recovery
# ==============================================================================
class Publication(Sandbox):
    def setUp(self):
        super().setUp()
        self.targets = {k: self.base / (k + ".nc") for k in ("a", "b", "c")}
        self.sources = {k: self.base / ("new-" + k) for k in self.targets}
        for k, path in self.sources.items():
            path.write_bytes(("updated " + k).encode())
            if k != "b":
                self.targets[k].write_text("original " + k)
        self.before = tx.snapshot(self.targets)
        self.hashes = {k: p.sha(v) for k, v in self.sources.items()}

    def publish(self, guard=lambda: None):
        tx.publish(
            self.targets, self.sources, self.hashes, self.before, self.state, "abc", guard, {}
        )

    def test_staging_failure_keeps_all_originals(self):
        self.sources["c"].write_text("corruption")
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.publish()
        self.assertEqual(tx.snapshot(self.targets), self.before)
        self.assertEqual(list(self.state.iterdir()), [])

    def test_partial_switch_rolls_back_new_and_existing_files(self):
        original = os.replace

        def fail(src, dst):
            if str(src).endswith(".stage") and dst == self.targets["c"]:
                raise OSError("injected rename failure")
            return original(src, dst)

        with mock.patch.object(os, "replace", side_effect=fail), self.assertRaises(OSError):
            self.publish()
        self.assertEqual(tx.snapshot(self.targets), self.before)
        self.assertEqual(list(self.state.iterdir()), [])
        self.publish()
        self.assertTrue(tx.recover(self.targets, self.state, "abc"))
        self.targets["a"].write_text("altered")
        with self.assertRaisesRegex(ValueError, "changed"):
            tx.recover(self.targets, self.state, "abc")

    def test_kill_after_switch_recovered_from_disk(self):
        def stop():
            if self.targets["b"].exists():
                raise InterruptedError()

        with (
            mock.patch.object(tx, "recover", side_effect=InterruptedError),
            self.assertRaises(InterruptedError),
        ):
            self.publish(stop)
        with self.assertRaisesRegex(ValueError, "Different"):
            tx.recover(self.targets, self.state, "wrong")
        self.assertFalse(tx.recover(self.targets, self.state, "abc"))
        self.assertEqual(tx.snapshot(self.targets), self.before)

    def test_crash_after_receipt_keeps_complete_release(self):
        with (
            mock.patch.object(tx, "cleanup", side_effect=InterruptedError),
            self.assertRaises(InterruptedError),
        ):
            self.publish()
        self.assertTrue(tx.recover(self.targets, self.state, "abc"))
        self.assertEqual({k: p.sha(f) for k, f in self.targets.items()}, self.hashes)
        self.assertEqual([f.name for f in self.state.iterdir()], ["published.json"])

    def test_symlinks_and_changed_destination(self):
        self.targets["b"].symlink_to(self.sources["a"])
        with self.assertRaisesRegex(ValueError, "link"):
            self.publish()
        self.targets["b"].unlink()
        self.targets["c"].write_text("other writer")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.publish()
        self.assertEqual(self.targets["c"].read_text(), "other writer")


# ==============================================================================
# Plan, resource limits, statistics and Phase 5 requirements
# ==============================================================================
class Guards(Sandbox):
    def test_groups(self):
        self.assertEqual(len(set(b.GROUPS)), 153)
        self.assertEqual(
            [p.mode(t) for _, _, t in b.GROUPS],
            ["whole"] * 9 + ["seasonal"] * 36 + ["monthly"] * 108,
        )
        targets = [path for g in b.GROUPS for path in b.targets(self.base, g).values()]
        self.assertEqual(len(set(targets)), 153 * 38)
        self.assertTrue(
            all("o2" in path.parts and "historical" not in path.parts for path in targets)
        )
        by_key = b.targets(self.base, ("ssp585", "2030-2040", "01"))
        self.assertEqual(
            by_key[b.MODELS[0] + "/fine"].relative_to(self.base).as_posix(),
            "downscaled/CNRM-ESM2-1/r1i1p1f2/ssp585/o2/0p05/2030-2040/monthly/"
            "ipcc_esgf_CNRM-ESM2-1_ssp585_r1i1p1f2_to_hindcast_o2_month_01_downscaled_2030-2040_grid_0p05_global.nc",
        )
        with self.assertRaises(ValueError):
            b.targets(self.base, ("ssp245", "2030-2040", "../chl"))
        self.assertEqual(str(p.dates("2050-2060", "DJF")[0].date()), "2049-12-01")
        self.assertEqual(str(p.dates("2050-2060", "02")[1].date()), "2060-02-29")

    def test_lock_and_node_limits(self):
        with r.slot(self.state, 1):
            with self.assertRaises(RuntimeError), r.slot(self.state, 1):
                self.fail()
            with r.slot(self.state, 2):
                with self.assertRaises(RuntimeError), r.slot(self.state, 2):
                    self.fail()
        with r.slot(self.state, 4), r.slot(self.state, 4), r.slot(self.state, 4), r.slot(self.state, 4):
            with self.assertRaises(RuntimeError), r.slot(self.state, 4):
                self.fail()
        with self.assertRaises(ValueError), r.slot(self.state, 5):
            self.fail()
        env = dict(
            SLURM_JOB_ID="1",
            SLURM_ARRAY_JOB_ID="1",
            SLURM_ARRAY_TASK_ID="0",
            SLURM_JOB_PARTITION="grit_nodes",
            SLURM_CPUS_PER_TASK="2",
            SLURM_MEM_PER_NODE="524288",
            SLURM_SUBMIT_DIR=str(self.base),
        )
        r.allocation(env, 0, "hpc-08", self.base)
        for host in ("hpc-09", "hpc-17", "hpc-11.grit.ucsb.edu"):
            with self.assertRaises(ValueError):
                r.allocation(env, 0, host, self.base)
        with self.assertRaises(ValueError):
            r.allocation(env, -1, "hpc-08", self.base)

    def test_bounded_retained_workspaces(self):
        folders = [cp.private_dir(self.state / f"group-{i:03d}") for i in range(3)]
        scratch = cp.private_dir(self.base / "scratch")
        first = r.workspace(folders[0], scratch, "1", "test")
        r.workspace(folders[1], scratch, "2", "test")
        with self.assertRaisesRegex(ValueError, "Resume retained groups"):
            r.workspace(folders[2], scratch, "3", "test")
        self.assertEqual(r.workspace(folders[0], scratch, "4", "test"), first)
        r.release_scratch(folders[0], scratch, "4", "test")
        r.workspace(folders[2], scratch, "5", "test")
        self.assertEqual(len(list(scratch.iterdir())), 2)

    def test_four_retained_workspaces_and_manual_recovery(self):
        folders = [cp.private_dir(self.state / f"group-{i:03d}") for i in range(5)]
        scratch = cp.private_dir(self.base / "scratch")
        paths = [r.workspace(folders[i], scratch, str(i), "test", 4) for i in range(4)]
        with self.assertRaisesRegex(ValueError, "Resume retained groups"):
            r.workspace(folders[4], scratch, "5", "test", 4)
        self.assertEqual(r.workspace(folders[3], scratch, "6", "test"), paths[3])
        self.assertEqual(len(list(scratch.iterdir())), 4)

    def test_independent_statistics(self):
        a = np.array(
            [
                [np.nan, 1, 1, 1],
                [np.nan, np.nan, 3, 1],
                [np.nan, np.nan, np.nan, 1],
                [np.nan, np.nan, np.nan, 1],
                [np.nan, np.nan, np.nan, 1],
            ]
        )
        counts = np.array([0, 1, 2, 5])
        mean = np.array([np.nan, 1, 2, 1])
        sd = np.array([np.nan, np.nan, 2**0.5, 0])
        wet = np.ones(4, dtype=bool)
        b.check_stats(a, counts, mean, sd, wet)
        with self.assertRaises(AssertionError):
            b.check_stats(a, counts, mean, np.nan_to_num(sd), wet)
        with self.assertRaises(AssertionError):
            b.check_stats(a, counts + 1, mean, sd, wet)
        with self.assertRaises(ValueError):
            b.check_stats(a, counts, mean, sd, ~wet)

    def test_requires_pilot_records(self):
        with self.assertRaises(ValueError):
            r.verify_pilot(self.base, "1", "x", {}, "1|RUNNING|0:0")
        report = self.base / "run-1"
        report.mkdir()
        m = self.base / "preflight.json"
        files = {"candidate/" + k: "sha" for k in (p.ADD, p.DELTA, "oxygen_transfer.py")}
        files["phase5_checkpoint.py"] = "sha"
        m.write_text(json.dumps(dict(cases=p.CASES, revisions=p.REVISIONS, files=files)))
        (report / "COMPLETE").write_text("1")
        rows = []
        for i, case in enumerate(p.CASES):
            row = dict(
                case=case,
                runs={k: dict(diagnostics={}) for k in p.REVISIONS},
                verified={k: dict(finite=5) for k in b.SHAPES},
            )
            folder = self.base / "checkpoints" / f"case-{i}"
            folder.mkdir(parents=True)
            cp.save(folder / "passed.json", dict(job="1", row=row))
            rows.append(dict(row, original_job="1"))
            path = report / f"case-{i}"
            path.mkdir()
            (path / "result.json").write_text(json.dumps(rows[-1]))
        summary = dict(
            job="1", node=p.NODE, preflight=p.sha(m), comparisons=rows, revisions=p.REVISIONS
        )
        path = report / "summary.json"
        path.write_text(json.dumps(summary))
        r.verify_pilot(self.base, "1", p.sha(m), files, "1|COMPLETED|0:0")
        rows.pop()
        path.write_text(json.dumps(summary))
        with self.assertRaises(ValueError):
            r.verify_pilot(self.base, "1", p.sha(m), files, "1|COMPLETED|0:0")


# ==============================================================================
# Five-model tests for whole windows, months and seasons
# ==============================================================================
class EndToEnd(Sandbox):
    def exercise(self, token):
        """Interrupt before the ensembles, resume, publish and verify a repeat run."""
        group = ("ssp245", "2050-2060", token)
        scripts = self.base / "bundle"
        with redirect_stdout(io.StringIO()):
            r.package(scripts)
        root = self.base / "SB5"
        scratch = cp.private_dir(self.base / "scratch")
        inputs = set()
        for i, model in enumerate(b.MODELS):
            paths = fixture(root, (model, *group))
            inputs.update(paths.values())
            with nc.Dataset(paths["future"], "r+") as ds:
                ds["o2"][0, 1] = 0.05 + i * 0.01
        shapes = {k: (1, 3, n, n) for k, n in dict(native=3, quarter=3, fine=11, coarse=3).items()}
        targets = b.targets(root, group)
        old = targets[b.MODELS[0] + "/fine"]
        old.parent.mkdir(parents=True)
        old.write_text("old")
        other = root / "unrelated.nc"
        other.write_text("untouched")

        def inventory():
            return dict(
                inputs={str(f): [p.identity(f)] for f in inputs},
                input_sha256={str(f): p.sha(f) for f in inputs},
            )

        original = inventory()

        def launch(job, apply):
            r.run_group(
                b.GROUPS.index(group),
                scripts,
                root,
                scratch,
                self.state,
                job,
                cp.digest(r.code(scripts)),
                inventory,
                shapes,
                apply=apply,
                workspace_limit=4 if group[2] == "02" else 2,
            )

        with (
            mock.patch.object(b, "ensemble", side_effect=InterruptedError),
            self.assertRaises(InterruptedError),
        ):
            launch("10", False)
        self.assertEqual(old.read_text(), "old")
        with mock.patch.object(b, "ensemble", wraps=b.ensemble) as ens:
            launch("11", False)
            self.assertEqual(ens.call_count, 2)
        self.assertEqual(old.read_text(), "old")
        self.assertFalse((self.state / "published.json").exists())
        self.assertEqual(r.recorded(self.state, group), ("validated", "11"))
        with mock.patch.object(p, "worker", side_effect=AssertionError("repeated worker")):
            launch("12", True)
            launch("13", True)
        self.assertEqual(r.recorded(self.state, group), ("published", "12"))
        self.assertEqual(list(scratch.iterdir()), [])
        self.assertEqual(tx.snapshot(targets), cp.load(self.state / "published.json")["published"])
        self.assertEqual(inventory(), original)
        self.assertEqual(other.read_text(), "untouched")
        for res in b.GRIDS:
            with nc.Dataset(targets[res + "/model_count"]) as ds:
                self.assertTrue((ds["model_count"][0, 1] == 5).all())
                self.assertTrue((ds["model_count"][0, 2] == 0).all())
            with nc.Dataset(targets[res + "/model_sd"]) as ds:
                self.assertTrue(np.ma.getmaskarray(ds["o2"][0, 2]).all())
            with nc.Dataset(targets[b.MODELS[0] + "/" + res]) as ds:
                self.assertEqual(
                    ds.downscaling_anomaly_file, str(targets[b.MODELS[0] + "/quarter"])
                )
        with (
            mock.patch.object(p, "identity", return_value=[1, 2, 3]),
            self.assertRaisesRegex(ValueError, "Published inputs"),
        ):
            launch("14", True)
        old.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Published product changed"):
            launch("14", True)

    def test_season(self):
        self.exercise("MAM")

    def test_month(self):
        self.exercise("02")

    def test_whole(self):
        self.exercise("")


# ==============================================================================
# Test entry point
# ==============================================================================
if __name__ == "__main__":
    unittest.main()
