#!/usr/bin/env python3
# ==============================================================================
#  Test the paper delivery inventory and both viewer previews offline
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. These tests do not inspect real data.
#
#  PAPER_NODE_TABLE=/path/to/step-16-grit-nodes.csv python3 -IB tests/test_paper_delivery.py -v
#  Use pinned local planner inputs, disposable bytes and recording commands.
#  Print results. Temporary fixtures are removed automatically.
# ==============================================================================

"""Check declared source identities, native slices and read-only viewer selection."""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ocean_pipeline as paper


# ==============================================================================
#  1. Fabricate an independent list of originals, expected exports and counts
# ==============================================================================

MEMBER = "future/IPSL-CM6A-LR/r1i1p1f1/ssp245/so/2050-2060/0p05/"
STEM = "ipcc_esgf_IPSL-CM6A-LR_ssp245_r1i1p1f1_to_glorys_so"
END = "_downscaled_2050-2060_grid_0p05_global"
SALT = MEMBER + STEM + END
JULY = MEMBER + "monthly/" + STEM + "_month_07" + END
SURFACE = "baseline/zos/0p05/glorys12v1_zos_clim_2006-2014"
COUNT = ("future/ensemble/model_count/ssp245/so/2050-2060/0p05/"
         "ocean_downscaling_ensemble_model_count_so_ssp245_2050-2060_0p05")
DEPTHS = ["_depth_0000p500m", "_depth_0600p000m"]
RUNNERS = {"stage": "run_stage_ocean_downscaling_sample_products.sh",
           "cog": "run_create_cog_sample_products.sh"}


def put(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(data)
    return sha256(data).hexdigest()


class Delivery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if "PAPER_NODE_TABLE" not in os.environ:
            raise unittest.SkipTest("Select the saved Step 16 table with PAPER_NODE_TABLE")
        cls.table = Path(os.environ["PAPER_NODE_TABLE"]).resolve()
        cls.local = paper.evidence(cls.table)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.inputs = self.root / "originals"
        self.listing = self.root / "approved.json"
        self.rasters = self.root / "raster inputs"
        self.staged = self.root / "sample"
        self.viewer = []
        self.items = []
        for stem in (SALT, SURFACE, COUNT, JULY):
            item = dict(variable="so", model="IPSL-CM6A-LR", member="r1i1p1f1", scenario="ssp245",
                        window="2050-2060", grid="0p05", period="whole", units="0.001",
                        role="full_depth", native_depths_m=[0.5, 600, 600.001, 5000],
                        mask_sha256=None, validation_sha256=sha256(("review" + stem).encode()).hexdigest(),
                        sha256=put(self.inputs / (stem + ".nc"), stem.encode()))
            if stem == SURFACE:
                item.update(variable="zos", model="baseline", member="baseline", scenario="baseline",
                            window="2006-2014", units="m", role="surface", native_depths_m=[])
            if stem == COUNT:
                item.update(model="ensemble", member="model_count", units="1", mask_sha256="c" * 64)
            if stem == JULY:
                item["period"] = "07"
            self.items.append(item)
            for token in ([""] if stem == SURFACE else DEPTHS):
                name = stem + token + ".tif"
                put(self.rasters / name, b"raster")
                if stem in (SALT, SURFACE):
                    self.viewer.append("depths/" + name)
                    put(self.staged / "depths" / name, b"raster")
        self.pin = self.review(self.items)

    def review(self, sources):
        record = dict(generation="fixture-1", decision="approved_for_offline_planning", sources=sources)
        digest = put(self.listing, json.dumps(record).encode())
        self.listing.chmod(0o600)
        return digest

    def build(self, pin=None, **options):
        return paper.paper_delivery.build(self.local, self.inputs, self.listing, pin or self.pin, **options)

    def test_full_originals_and_shared_slices(self):
        result = self.build()
        self.assertFalse(result["production_enabled"] or result["publish"])
        salt, surface, count, july = result["originals"]
        self.assertEqual([x["group"] for x in result["originals"]], ["4", None, "4", "103"])
        self.assertEqual(salt["source"]["native_depths_m"], [0.5, 600, 600.001, 5000])
        self.assertEqual([s["depth_m"] for s in salt["slices"]], [0.5, 600])
        self.assertEqual(surface["slices"][0]["netcdf"], SURFACE + ".nc")
        self.assertEqual(len(surface["slices"]), 1)
        self.assertEqual(count["slices"][1]["parquet"], COUNT + DEPTHS[1] + ".parquet")
        self.assertFalse(count["viewer"] or july["viewer"])
        self.assertEqual(result["viewer_paths"], sorted(self.viewer))
        self.assertEqual((result["depths_rows"], result["combined_rows"]), (3, 3))

    def test_invalid_source_metadata(self):
        changes = [
            (0, dict(variable="zooc")), (0, dict(grid="0p25")), (0, dict(member="001")),
            (0, dict(scenario="rcp85")), (0, dict(period="whole,DJF")), (0, dict(units="")),
            (0, dict(role="depth")), (0, dict(role="pelagic")), (0, dict(depth_bin_min=0)),
            (0, dict(validation_sha256=None)), (1, dict(native_depths_m=[0])),
            (2, dict(mask_sha256=None)), (2, dict(period="DJF")), (2, dict(member="median")),
        ]
        changes += [(0, dict(variable=v)) for v in ("chl", "ph", "current_speed", "o2")]
        changes += [(0, dict(native_depths_m=z)) for z in
                    ([], [-1], [601], [0.5, 0.5], [2, 1], [1, 1.0001], [1, False], [float("nan")])]
        for i, change in changes:
            items = deepcopy(self.items)
            items[i].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.build(self.review(items))

    def test_renamed_or_retired_products(self):
        src = self.inputs / (SALT + ".nc")
        for suffix in ("_depth_0000p500m", "_layer_0-100", "_zone_epipelagic", "_month_01"):
            wrong = self.inputs / (SALT + suffix + ".nc")
            src.rename(wrong)
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                self.build()
            wrong.rename(src)

    def test_gaps_duplicates_and_unchanged_timestamp(self):
        for items in ([], self.items[1:], self.items + self.items[:1]):
            with self.assertRaises(ValueError):
                self.build(self.review(items))
        self.review(self.items)
        with self.assertRaises(ValueError):
            self.build("a" * 64)
        src = self.inputs / (SALT + ".nc")
        before = src.stat()
        src.write_bytes(b"x" * before.st_size)
        os.utime(src, ns=(before.st_atime_ns, before.st_mtime_ns))
        with self.assertRaisesRegex(ValueError, "Content mismatch"):
            self.build()

    def test_alias_and_unexpected_subtree(self):
        proxy = self.root / "alias"
        proxy.symlink_to(self.inputs)
        with self.assertRaises(ValueError):
            paper.paper_delivery.build(self.local, proxy, self.listing, self.pin)
        (self.inputs / "layers").mkdir()
        with self.assertRaises(ValueError):
            self.build()


# ==============================================================================
#  2. Verify the actual preview commands with no scheduler or GDAL on PATH
# ==============================================================================

    def prepare_commands(self):
        tools = self.root / "bin"
        tools.mkdir()
        for command in ("bash", "dirname", "find", "sort"):
            (tools / command).symlink_to(shutil.which(command, path="/bin:/usr/bin"))
        (tools / "python3").symlink_to(sys.executable)
        for name in ("mkdir", "sbatch", "srun", "sacct", "squeue", "gdal_translate", "gdalinfo",
                     "cp", "mv", "rsync", "rm"):
            stub = tools / name
            stub.write_text('#!/bin/bash\necho "$0" >> "$CALLS"\nexit 90\n')
            stub.chmod(0o700)
        self.env = dict(PATH=str(tools), CALLS=str(self.root / "calls"),
                        PAPER_NODE_TABLE=str(self.table), DELIVERY_LIST=str(self.listing),
                        DELIVERY_SHA256=self.pin, DELIVERY_ROOT=str(self.inputs),
                        SOURCE_ROOT=str(self.staged), DEPTHS_SOURCE_ROOT=str(self.rasters),
                        STAGE_ROOT=str(self.root / "new stage"), COG_ROOT=str(self.root / "new cog"))

    def snapshot(self):
        return {p: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                for p in self.root.rglob("*") if not p.is_symlink()}

    def preview(self, mode, ok=True, **settings):
        before = self.snapshot()
        result = subprocess.run([ROOT / "scripts/runners/products" / RUNNERS[mode]],
                                env={**self.env, **settings}, cwd=self.root, capture_output=True,
                                text=True, timeout=15)
        self.assertEqual(before, self.snapshot())
        self.assertFalse((self.root / "calls").exists())
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        if ok:
            self.assertIn("Preview only", result.stdout)
            summary, _ = json.JSONDecoder().raw_decode(result.stdout[result.stdout.index("{"):])
            self.assertEqual(summary["viewer_paths"], sorted(self.viewer))
            self.assertEqual(summary["combined_rows"], 3)
        return result.stdout

    def test_preview_default_and_explicit(self):
        self.prepare_commands()
        for mode in RUNNERS:
            self.assertEqual(self.preview(mode), self.preview(mode, DRY_RUN="yes",
                                                              EXPECT_COMBINED_ROWS="3"))
        self.assertIn("without conversion", self.preview("cog", SUBMIT_MODE="validate_only"))
        self.assertIn("with conversion", self.preview("cog", SUBMIT_MODE="single"))
        self.assertIn("Plan conversion for depths/future/IPSL-CM6A-LR/r1i1p1f1/ssp245",
                      self.preview("cog"))

    def test_no_submission_or_writes_on_rejection(self):
        self.prepare_commands()
        for mode in RUNNERS:
            for invalid in (dict(DRY_RUN="no"), dict(DRY_RUN="YES"), dict(DRY_RUN=""),
                            dict(PRODUCT_FAMILIES="layers depths"), dict(RESOLUTION="0p25"),
                            dict(EXPECT_DEPTHS_ROWS="2"), dict(DELIVERY_SHA256="0" * 64)):
                with self.subTest(mode=mode, invalid=invalid):
                    self.preview(mode, False, **invalid)
        self.preview("stage", False, CLEAN_STAGE_ROOT="yes")
        self.preview("stage", False, STAGE_MANIFESTS="invalid")
        (self.rasters / "pelagic").mkdir()
        self.preview("stage", False)
        put(self.staged / ("depths/" + COUNT + DEPTHS[0] + ".tif"), b"wrong")
        self.preview("cog", False, SUBMIT_MODE="single")
        (self.staged / "layers").mkdir()
        self.preview("cog", False)

    def test_missing_or_redirected_viewer_inputs(self):
        self.prepare_commands()
        self.preview("stage", False, DEPTHS_SOURCE_ROOT=str(self.root / "missing"))
        target = self.staged / self.viewer[0]
        target.rename(self.root / "other")
        self.preview("cog", False)
        target.symlink_to(self.root / "other")
        self.preview("cog", False)

    def test_public_delivery_command(self):
        self.prepare_commands()
        before = self.snapshot()
        raw = subprocess.check_output(
            [sys.executable, "-IB", ROOT / "scripts/ocean_pipeline.py", "delivery",
             "--node-table", self.table, "--source-root", self.inputs,
             "--source-list", self.listing, "--source-sha256", self.pin],
            cwd=self.root, env=self.env, timeout=15,
        )
        report = json.loads(raw)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(report["source_list_sha256"], self.pin)
        self.assertEqual(report["evidence"]["interface"], 3)
        self.assertEqual(sum(len(row["slices"]) for row in report["originals"]), 7)
        self.assertEqual(report["viewer_paths"], sorted(self.viewer))

    def test_no_viewer_for_a_season_or_count_only(self):
        season = {**self.items[0], "period": "DJF"}
        path, group, eligible, _ = paper.paper_delivery.original(self.local, season)
        self.assertEqual(group, "13")
        self.assertIn("/seasonal/", str(path))
        self.assertFalse(eligible)
        only = self.root / "counts"
        put(only / (COUNT + ".nc"), COUNT.encode())
        pin = self.review(self.items[2:3])
        with self.assertRaisesRegex(ValueError, "No eligible viewer"):
            paper.paper_delivery.build(self.local, only, self.listing, pin, cog=self.staged)


if __name__ == "__main__":
    unittest.main()
