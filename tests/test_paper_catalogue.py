#!/usr/bin/env python3
# ==============================================================================
#  Exercise private catalogue recovery with synthetic fields
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. No scheduler or real data.
#
#  PAPER_NODE_TABLE=/path/to/step-16-grit-nodes.csv python3 -IB tests/test_paper_catalogue.py -v
#  Read local pins. Write only disposable fixtures. Print test results.
# ==============================================================================

"""Check independent file identities, source replay and crash boundaries."""

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_paper_derivatives as derivatives
from lib import paper_catalogue as catalogue

fixtures = derivatives.fixtures
digest = fixtures.digest
SALT = str(Path(fixtures.CURATED, fixtures.NAME + ".nc"))
HEIGHT = str(fixtures.HEIGHT)


def record(path):
    return json.loads((path / "catalogue.json").read_bytes())["record"]


def damage(path):
    before = path.stat()
    original = path.read_bytes()
    path.write_bytes(bytes([original[0] ^ 1]) + original[1:])
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))


class Catalogue(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        derivatives.Derivatives.setUpClass()

    def setUp(self):
        self.case = fixtures.NetCDF()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        f = self.case
        f.add(f.source / HEIGHT, "zos")
        self.root = f.root / "catalogue"
        self.current = self.root / "current"
        self.prepare()

    def prepare(self, **options):
        f = self.case
        result = f.run_private(**options)
        self.args = dict(netcdf_root=f.work, source_list=f.listing, source_sha256=digest(f.listing),
                         review_sha256=result["sha256"], destination=self.root)

    def refresh(self, **options):
        return catalogue.refresh(self.case.local, **self.args, **options)

    def cli(self):
        f = self.case
        cmd = [sys.executable, "-IB", fixtures.ROOT / "scripts/ocean_pipeline.py",
               "catalogue", "--node-table", f.table]
        for key, value in self.args.items():
            cmd.extend(["--" + key.replace("_", "-"), value])
        return subprocess.run(cmd, cwd=f.root, capture_output=True, text=True, timeout=60)

    def test_complete_and_replay(self):
        run = self.cli()
        self.assertEqual(run.returncode, 0, run.stderr)
        result = json.loads(run.stdout)
        path = self.current.resolve(strict=True)
        self.assertEqual(str(path), result["release"])
        self.assertFalse(result["publish"] or result["production_enabled"])
        self.assertEqual(set(result["regenerated"]), {SALT, HEIGHT})
        report = record(path)
        self.assertEqual(len(report["manifests"]), 6)
        self.assertEqual(report["request"]["recipe"]["parquet"], derivatives.formats.table_engine())
        self.assertEqual(len(report["viewer_paths"]), 3)
        for name, pin in report["files"].items():
            self.assertEqual(digest(path / name), pin)
        before = derivatives.snapshot(self.root)
        with patch.object(catalogue.delivery, "produce", side_effect=AssertionError):
            self.assertEqual(self.refresh()["regenerated"], [])
        self.assertEqual(before, derivatives.snapshot(self.root))

    def test_selective_refresh_and_unselected_drift(self):
        self.refresh()
        first = self.current.resolve()
        previous = record(first)
        f = self.case
        f.work = f.root / "new"
        with fixtures.nc.Dataset(f.salt, "r+") as ds:
            ds["so"][0, 0, 1, 1] = 1.25
        f.items[0]["sha256"] = digest(f.salt)
        self.prepare()
        with self.assertRaisesRegex(ValueError, "unselected"):
            self.refresh(select=[HEIGHT])
        self.assertEqual(self.current.resolve(), first)
        self.assertEqual(self.refresh(select=[SALT])["regenerated"], [SALT])
        new = self.current.resolve()
        self.assertNotEqual(new, first)
        rows = derivatives.rows(new / derivatives.TABLE / "parquet_manifest.csv")
        self.assertEqual({r["source_list_sha256"] for r in rows}, {digest(f.listing)})
        self.assertEqual(record(new)["entries"][HEIGHT], previous["entries"][HEIGHT])
        self.assertNotEqual(record(new)["entries"][SALT], previous["entries"][SALT])
        self.assertEqual(record(first), previous)
        self.assertTrue(all(digest(new / r["source_file"]) == r["slice_sha256"] for r in rows))

    def interrupt(self, boundary):
        """End the actual writer process with no exception handlers or cleanup."""
        child = """
import os, sys
sys.path.insert(0, sys.argv.pop(1))
import ocean_pipeline as app
from lib import paper_catalogue as catalogue
where = sys.argv.pop(1)
save = catalogue.build_source
switch = catalogue.switch
def stop(*args):
    if where == 'after-source':
        save(*args)
    elif where == 'after-switch':
        switch(*args)
    os._exit(67)
if where.endswith('source'):
    catalogue.build_source = stop
elif where == 'assembly':
    catalogue.delivery.manifests = stop
else:
    catalogue.switch = stop
app.main()
"""
        cmd = [sys.executable, "-IB", "-c", child, fixtures.ROOT / "scripts", boundary,
               "catalogue", "--node-table", self.case.table]
        for key, value in self.args.items():
            cmd.extend(["--" + key.replace("_", "-"), value])
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 67, result.stderr)

    def test_sealed_source_and_competing_monitor(self):
        self.interrupt("after-source")
        self.assertFalse(os.path.lexists(self.current))
        with catalogue.ownership(self.case.local.observer, self.root, self.case.work):
            contender = self.cli()
            self.assertNotEqual(contender.returncode, 0)
            self.assertIn("temporarily unavailable", contender.stderr.lower())
        self.assertEqual(self.refresh()["regenerated"], [HEIGHT])
        self.assertEqual(len(list((self.root / "objects").iterdir())), 2)

    def test_unsealed_source_requires_one_matching_approval(self):
        self.interrupt("before-source")
        last = sorted((self.root / "history").iterdir())[-1]
        attempt = json.loads(last.read_text())["record"]["changes"]["running"]["attempt"]
        for wrong in (None, "x" * 32):
            with self.assertRaisesRegex(ValueError, "Unsealed"):
                self.refresh(approve_retry=wrong)
        self.assertFalse(os.path.lexists(self.current))
        self.refresh(approve_retry=attempt)
        self.assertNotEqual(record(self.current)["entries"][SALT]["attempt"], attempt)
        with self.assertRaises(ValueError):
            self.refresh(approve_retry=attempt)

    def test_interrupted_assembly_uses_seals(self):
        self.interrupt("assembly")
        self.assertFalse(os.path.lexists(self.current))
        self.assertEqual(self.refresh()["regenerated"], [])
        self.assertEqual(len(record(self.current)["manifests"]), 6)

    def test_interrupt_before_and_after_switch(self):
        self.refresh()
        old = self.current.resolve()
        self.case.work = self.case.root / "revised"
        self.case.items[0]["validation_sha256"] = "a" * 64
        self.prepare()
        self.interrupt("before-switch")
        self.assertEqual(old, self.current.resolve())
        self.interrupt("after-switch")
        new = self.current.resolve()
        self.assertNotEqual(new, old)
        with patch.object(catalogue, "switch", side_effect=AssertionError):
            self.assertEqual(self.refresh()["regenerated"], [])
        self.assertEqual(new, self.current.resolve())
        self.assertEqual(len(list((self.root / "releases").iterdir())), 2)

    def test_same_size_damage_to_retained_object(self):
        self.refresh()
        path = next((self.root / "objects").rglob("*.parquet"))
        damage(path)
        with self.assertRaisesRegex(ValueError, "Content mismatch"):
            self.refresh()

    def test_changed_manifest_and_extra_legacy_tree(self):
        self.refresh()
        path = self.current.resolve()
        damage(next(path.rglob("*.csv")))
        with self.assertRaisesRegex(ValueError, "Content mismatch"):
            self.refresh()
        (path / "ocean_downscaling_products_layers").mkdir()
        with self.assertRaisesRegex(ValueError, "Unexpected subtree"):
            self.refresh()

    def test_reject_wrong_filter_or_missing_inventory(self):
        for invalid in ([SALT], ["pelagic"], [SALT, SALT]):
            with self.assertRaises(ValueError):
                self.refresh(select=invalid)
        self.refresh()
        f = self.case
        f.work = f.root / "reduced"
        f.source = f.root / "subset"
        f.items = []
        f.add(f.source / HEIGHT, "zos")
        self.prepare()
        with self.assertRaisesRegex(ValueError, "Orphans"):
            self.refresh()

    def test_count_mask_and_viewer_filter(self):
        f = self.case
        f.add(f.source / fixtures.COUNT, "model_count")
        masks = f.root / "masks"
        masks.mkdir()
        mask = f.root / "wet.nc"
        with fixtures.nc.Dataset(mask, "w") as ds:
            fixtures.axes(ds)
            wet = ds.createVariable("wet", "i1", ("depth", "lat", "lon"))
            wet[:] = 1
            wet[:, 0, 0] = 0
        pin = digest(mask)
        mask.rename(masks / (pin + ".nc"))
        f.items[-1]["mask_sha256"] = pin
        f.work = f.root / "with-counts"
        self.prepare(mask_root=masks)
        self.refresh()
        path = self.current.resolve()
        self.assertEqual(len(record(path)["viewer_paths"]), 3)
        self.assertFalse(list((path / derivatives.COG).rglob("*model_count*")))
        self.assertEqual(len(list((path / derivatives.TABLE).rglob("*.parquet"))), 5)
        self.assertEqual(digest(path / "masks" / (pin + ".nc")), pin)
        damage(f.work / "masks" / (pin + ".nc"))
        with self.assertRaisesRegex(ValueError, "Content mismatch"):
            self.refresh(select=[HEIGHT])

    def test_missing_history_tail_blocks_reuse(self):
        self.refresh()
        last = sorted((self.root / "history").iterdir())[-1]
        last.rename(self.root / "saved-event")
        with self.assertRaisesRegex(ValueError, "Content mismatch"):
            self.refresh()

    def test_reject_changed_pointer_during_refresh(self):
        self.refresh()
        old = self.current.resolve()
        self.case.work = self.case.root / "new"
        self.case.items[0]["validation_sha256"] = "b" * 64
        self.prepare()
        self.interrupt("before-switch")
        self.current.rename(self.root / "saved-pointer")
        self.current.symlink_to("releases/unrecognised")
        with self.assertRaisesRegex(ValueError, "pointer"):
            self.refresh()
        self.assertEqual(os.readlink(self.current), "releases/unrecognised")
        self.assertEqual((self.root / "saved-pointer").resolve(), old)

    def test_changed_evidence_during_assembly(self):
        original = catalogue.assemble

        def drift(*args):
            original(*args)
            damage(self.case.listing)

        with patch.object(catalogue, "assemble", drift), self.assertRaisesRegex(ValueError, "Content mismatch"):
            self.refresh()
        self.assertFalse(os.path.lexists(self.current))

    def test_changed_generation_cannot_carry_unselected_fields(self):
        self.refresh()
        f = self.case
        f.work = f.root / "new"
        pin = f.pin

        def changed():
            pin()
            f.listing.write_text(f.listing.read_text().replace('"fixture"', '"next"'))
            return digest(f.listing)

        with patch.object(f, "pin", changed):
            self.prepare()
        with self.assertRaisesRegex(ValueError, "unselected"):
            self.refresh(select=[SALT])
        self.assertEqual(set(self.refresh()["regenerated"]), {SALT, HEIGHT})

    def test_no_driver_or_preview_never_reserves(self):
        with patch.dict(os.environ, DRY_RUN="yes"), self.assertRaises(ValueError):
            self.refresh()
        with patch.object(catalogue.delivery.gdal, "GetDriverByName", return_value=None):
            with self.assertRaisesRegex(ValueError, "GeoTIFF"):
                self.refresh()
        self.assertFalse(self.root.exists())


if __name__ == "__main__":
    unittest.main()
