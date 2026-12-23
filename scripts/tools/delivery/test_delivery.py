#!/usr/bin/env python3
# ==============================================================================
#  Offline tests for the ocean delivery pipeline
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Use synthetic NetCDF files and private temporary workspaces only
#
#  See docs/ocean_delivery.md for usage and recovery.
# ==============================================================================

import csv
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import netCDF4 as nc
import numpy as np

import delivery as d
import products as pr
from test_phase5 import fixture


class Sandbox(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.catalogue = self.root / pr.RAW
        self.workspace = self.root / "delivery"

    def source(self, token="", grid="0p05", var="o2", count=False):
        model = pr.b.MODELS[0]
        member = pr.c.member(model)
        scenario, window = "ssp585", "2090-2100"
        if count:
            model, member = "ensemble", "model_count"
        parent = self.catalogue / "future" / model / member / scenario / var / window / grid
        if token:
            parent = parent / pr.p.mode(token)
        parent.mkdir(parents=True, exist_ok=True)
        path = parent / f"test_{var}_{scenario}_{pr.p.tag(token)}{window}_{grid}.nc"
        sample = fixture(self.root / "fixtures", (pr.b.MODELS[0], scenario, window, token))[
            "future"
        ]
        with nc.Dataset(sample) as src, nc.Dataset(path, "w") as out:
            out.setncatts(src.__dict__)
            for name, dim in src.dimensions.items():
                if var in pr.SURFACE and name == "depth":
                    continue
                out.createDimension(name, len(dim))
            for name, v in src.variables.items():
                if (
                    name in ("o2", "climatology_bnds")
                    or name not in out.dimensions
                    and name != "time_bnds"
                ):
                    continue
                out.createVariable(name, v.dtype, v.dimensions)
                out[name].setncatts(v.__dict__)
                out[name][:] = v[:]
            for axis in ("lat", "lon"):
                out[axis][:] = np.arange(3) * float(grid.replace("p", "."))
            field = "model_count" if count else var
            if var in pr.SURFACE:
                data = out.createVariable(field, "f4", ("time", "lat", "lon"))
                data[:] = 1
                data.units = "m"
            else:
                out["depth"][:] = [0.5, 5, 700]
                data = out.createVariable(field, "f4", pr.p.DIMS, fill_value=-9999)
                data.units = "1" if count else "mmol m-3"
                data[:] = 2
                data[0, 1] = 4
                data[0, 1, 0, 0] = np.ma.masked
                data[0, :, -1, -1] = np.ma.masked
        return path

    def items(self):
        return {pr.identity(x): x for x in d.discover(self.catalogue)}


class Selection(Sandbox):
    def test_every_projection(self):
        for group in pr.b.GROUPS:
            for variable in pr.c.VARIABLES:
                for grid in pr.b.GRIDS:
                    model = pr.b.MODELS[0]
                    scenario, window, token = group
                    path = Path(model) / pr.c.member(model) / scenario / variable / grid / window
                    if token:
                        path = path / pr.p.mode(token)
                    path = path / f"test_{pr.p.tag(token)}{window}.nc"
                    meta = pr.product(path, True)
                    self.assertEqual(meta["period"], token)
                    self.assertEqual(meta["families"], ["depths"])
                    self.assertEqual(meta["viewer"], not token and grid == "0p05")
                    self.assertEqual(pr.product(Path(meta["relative"])), meta)
        self.assertEqual(len(pr.b.GROUPS), 153)

    def test_archived_release_cannot_be_carried_forward(self):
        release = self.workspace / "releases" / "old"
        release.mkdir(parents=True)
        (self.workspace / "current").symlink_to(release)
        for retired in ("layers", "pelagic"):
            item = {"families": ["depths", retired]}
            d.cp.save(release / "catalogue.json", {"entries": {"old": {"item": item}}})
            with self.assertRaisesRegex(ValueError, "Mixed catalogue"):
                d.current(self.workspace)
            self.assertEqual((self.workspace / "current").resolve(), release)

    def test_exclude_archived_netcdf(self):
        src = self.source()
        for suffix in ("_layer_0000_0025m", "_zone_epipelagic_0000_0200m"):
            path = src.with_name(src.stem + suffix + ".nc")
            with self.assertRaisesRegex(ValueError, "Retired vertical product"):
                pr.product(path.relative_to(self.catalogue))

    def test_staging_refuses_mixed_trees_and_cleanup(self):
        workers = pr.exports.TOOLS
        target = self.root / "existing"
        frozen = target / "layers" / "old.tif"
        frozen.parent.mkdir(parents=True)
        frozen.write_bytes(b"frozen")
        for name, options in (
            ("viewer", {"STAGE_ROOT": target}),
            ("viewer", {"STAGE_ROOT": target, "CLEAN_STAGE_ROOT": "yes"}),
            ("viewer", {"STAGE_ROOT": self.root / "new", "PRODUCT_FAMILIES": "pelagic"}),
            ("cog", {"COG_ROOT": target}),
            ("cog", {"COG_ROOT": self.root / "new", "EXPECT_LAYERS_ROWS": "5"}),
        ):
            result = subprocess.run(
                ["bash", workers / pr.exports.WORKERS[name]],
                env=dict(
                    PATH=os.environ["PATH"],
                    SOURCE_ROOT=str(self.root),
                    DEPTHS_SOURCE_ROOT=str(self.root),
                    DRY_RUN="no",
                    EXPECT_DEPTHS_ROWS="2",
                    **{k: str(v) for k, v in options.items()},
                ),
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("ERROR:", result.stderr)
            self.assertEqual(frozen.read_bytes(), b"frozen")
            self.assertFalse((self.root / "new").exists())

    def test_oxygen_receipt_required(self):
        with (
            patch.object(pr.c, "STATE", self.root / "missing"),
            self.assertRaises(FileNotFoundError),
        ):
            list(pr.published("8"))
        with (
            patch.object(pr.c, "receipt", return_value={"pending_exports": []}),
            patch.object(pr.c, "check_coverage"),
            self.assertRaisesRegex(ValueError, "Incomplete"),
        ):
            list(pr.published("0"))

    def test_counts_and_surface(self):
        self.source("DJF", count=True)
        self.source(var="zos")
        for item in self.items().values():
            with nc.Dataset(item["source"]) as src:
                if item["field"] == "model_count":
                    self.assertEqual(item["families"], ["depths"])
                    self.assertFalse(item["viewer"])
                    self.assertEqual(len(list(pr.expected(src, item, "depths"))), 2)
                    with self.assertRaises(ValueError):
                        list(pr.expected(src, item, "layers"))
                else:
                    self.assertEqual(list(pr.expected(src, item, "depths"))[0][1:], (None, None))

    def test_wet_mask_and_zero_support(self):
        source = self.source(count=True)
        with nc.Dataset(source, "r+") as ds, nc.Dataset(self.root / "wet.nc", "w") as mask:
            for axis in pr.p.DIMS[1:]:
                mask.createDimension(axis, 3)
                mask.createVariable(axis, "f8", (axis,))[:] = ds[axis][:]
            wet = mask.createVariable("wet", "i1", pr.p.DIMS[1:])
            wet[:] = 1
            wet[:, 0, 0] = 0
            counts = ds["model_count"]
            counts[:] = 0
            counts[0, 0, 1, 1] = 5
            pr.verify_mask(ds, mask)
            counts[0, 0, 0, 0] = 1
            with self.assertRaises(ValueError):
                pr.verify_mask(ds, mask)

    def test_published_counts_have_matching_mask(self):
        sources = pr.exports.sources(0)
        paths = pr.b.targets(pr.p.SB5, pr.b.GROUPS[0])
        report = dict(
            pending_exports=list(map(str, sources.values())),
            outputs={key: "sha-" + key for key in paths},
        )
        with (
            patch.object(pr.c, "receipt", return_value=report),
            patch.object(pr.c, "check_coverage"),
        ):
            items = list(pr.published("0"))
        self.assertEqual(len(items), 16)
        self.assertEqual(
            sorted(x["mask_sha256"] for x in items if "mask" in x), ["sha-0p05/wet", "sha-0p25/wet"]
        )

    def test_bad_directory_or_grid(self):
        with self.assertRaises(ValueError):
            pr.product(Path("baseline/o2/0p05/seasonal/test_month_01_2006-2014.nc"))
        with self.assertRaises(ValueError):
            pr.product(Path("baseline/chl/0p10/test_2006-2014.nc"))
        with self.assertRaises(ValueError):
            pr.product(Path("baseline/o2/0p05/../test_2006-2014.nc"))

    def test_depth_centres_and_cutoff(self):
        src = self.source()
        item = next(iter(self.items().values()))
        with nc.Dataset(src, "r+") as ds:
            ds["depth"][:] = [0.494, 600, 600.1]
            products = list(pr.expected(ds, item, "depths"))
            self.assertEqual([x[1] for x in products], [0, 1])
            self.assertEqual(products[-1][2], 600)
            ds["depth"][:] = [0.494, 600, 599]
            with self.assertRaisesRegex(ValueError, "Invalid depths"):
                list(pr.expected(ds, item, "depths"))

    def test_workspace_guard(self):
        with self.assertRaises(ValueError):
            d.execute(pr.p.SB5 / "delivery", {}, 1)
        with self.assertRaises(ValueError):
            d.execute(self.root, {}, 3)
        self.source()
        with self.assertRaises(ValueError):
            d.execute(self.root, self.items(), 1)
        with self.assertRaises(ValueError):
            d.local_path(self.root, "../unsafe")

    def test_changed_source_and_incomplete_copy(self):
        path = self.source()
        item = next(iter(self.items().values()))
        item["expected"] = pr.p.sha(path)
        self.assertTrue(d.valid(path.parent, {path.name: item["expected"]}))
        with nc.Dataset(path, "r+") as ds:
            ds["o2"][0, 0] = 99
        self.assertFalse(d.valid(path.parent, {path.name: item["expected"]}))
        with self.assertRaisesRegex(ValueError, "Changed published"):
            d.check_source(item)

    def test_incomplete_manifest(self):
        raster = self.root / "sample.tif"
        raster.touch()
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            d.manifests(self.root, {self.root / "geotiff_manifest.csv": (["relative_path"], {})})


@unittest.skipUnless(
    os.environ.get("DELIVERY_TESTS") == "yes", "Optional GDAL and PyArrow integration"
)
class Integration(Sandbox):
    def test_refresh_resume_and_failed_switch(self):
        source = self.source()
        self.source("DJF", "0p25", "zos")
        items = self.items()
        d.execute(self.workspace, items, 2)
        first, _ = d.current(self.workspace)
        self.assertEqual(len(list((first / pr.COG).rglob("*.tif"))), 2)
        self.assertEqual(len(list((first / (pr.RAW + "_depths")).rglob("*.nc"))), 3)
        self.assertFalse(any("pelagic" in p.name or "layers" in p.name for p in first.rglob("*")))
        with nc.Dataset(first / pr.RAW / source.relative_to(self.catalogue)) as ds:
            self.assertEqual(len(ds["depth"]), 3)
        folder = first / (pr.RAW + "_depths_geotiff")
        with (folder / "geotiff_manifest.csv").open() as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(Path(r["geotiff_file"]).is_file() for r in rows))
        for tree in (pr.VIEW, pr.COG):
            indexes = first / tree / "manifests"
            combined = indexes / "geotiff_manifest.csv"
            depths = indexes / "depths_geotiff_manifest.csv"
            self.assertEqual(set(indexes.iterdir()), {combined, depths})
            self.assertEqual(combined.read_bytes(), depths.read_bytes())
            with combined.open() as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 2)
            for row in rows:
                self.assertEqual(row["product_type"], "depths")
                self.assertTrue(row["staged_relative_path"].startswith("depths/"))
                self.assertTrue(Path(row["staged_file"]).is_file())
        d.execute(self.workspace, items, 1)
        self.assertEqual(d.current(self.workspace)[0], first)
        self.assertEqual(d.cp.load(self.workspace / "progress.json")["reused"], 2)

        with nc.Dataset(source, "r+") as ds:
            ds["o2"][0, 0, 0, 0] = 5
        selected = {k: v for k, v in items.items() if v["variable"] == "o2"}
        with (
            patch.object(d, "manifests", side_effect=OSError("simulated interruption")),
            self.assertRaises(OSError),
        ):
            d.execute(self.workspace, selected, 1)
        self.assertEqual(d.current(self.workspace)[0], first)
        self.assertEqual(d.cp.load(self.workspace / "progress.json")["status"], "failed")
        d.execute(self.workspace, selected, 1)
        second, index = d.current(self.workspace)
        self.assertNotEqual(first, second)
        self.assertEqual(len(index["entries"]), 2)
        self.assertEqual(d.cp.load(self.workspace / "progress.json")["reused"], 1)
        self.assertEqual(len(list((second / pr.VIEW).rglob("*.tif"))), 2)
        with nc.Dataset(second / pr.RAW / source.relative_to(self.catalogue)) as ds:
            self.assertEqual(ds["o2"][0, 0, 0, 0], 5)
        with nc.Dataset(first / pr.RAW / source.relative_to(self.catalogue)) as ds:
            self.assertEqual(ds["o2"][0, 0, 0, 0], 2)

    def test_standalone_viewer_selection(self):
        source = self.root / "rasters"
        source.mkdir()
        dest = self.root / "viewer"
        with (source / "geotiff_manifest.csv").open("w") as stream:
            writer = csv.writer(stream)
            writer.writerow(["geotiff_file", "variable", "scale_factor"])
            for name in (
                "one_depth_0600p000m.tif",
                "two_depth_0600p001m.tif",
                "three_depth_0643p567m.tif",
                "monthly/month_04.tif",
                "seasonal/season_DJF.tif",
            ):
                path = source / "baseline/o2/0p05" / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
                writer.writerow([path, "o2", "1000"])
        pr.exports.worker(
            self.root, "viewer", DEPTHS_SOURCE_ROOT=source, STAGE_ROOT=dest, DRY_RUN="no"
        )
        self.assertEqual([p.name for p in dest.rglob("*.tif")], ["one_depth_0600p000m.tif"])
        with (dest / "manifests/geotiff_manifest.csv").open() as stream:
            self.assertEqual([r["product_type"] for r in csv.DictReader(stream)], ["depths"])

    def test_cog_rejects_mixed_or_inconsistent_manifests(self):
        source = self.root / "source"
        manifests = source / "manifests"
        manifests.mkdir(parents=True)
        (source / "depths").mkdir()
        header = "product_type,staged_relative_path"
        good = "depths,depths/example.tif"
        (manifests / "depths_geotiff_manifest.csv").write_text(header + "\n" + good + "\n")
        for number, bad in enumerate(("layers,layers/binned.tif", "depths,depths/other.tif")):
            (manifests / "geotiff_manifest.csv").write_text(header + "\n" + bad + "\n")
            work = self.root / str(number)
            work.mkdir()
            dest = work / "cogs"
            with self.assertRaises(subprocess.CalledProcessError):
                pr.exports.worker(
                    work,
                    "cog",
                    SOURCE_ROOT=source,
                    COG_ROOT=dest,
                    EXPECT_DEPTHS_ROWS=1,
                    CONVERT_FILES="no",
                    VALIDATE="no",
                    WRITE_MANIFESTS="yes",
                )
            self.assertFalse(list(dest.rglob("*.csv")))
            self.assertRegex(
                (work / "cog.log").read_text(), "Invalid individual-depth|manifests disagree"
            )

    def test_monthly_counts(self):
        self.source("02", "0p25", count=True)
        d.execute(self.workspace, self.items(), 1)
        release, _ = d.current(self.workspace)
        self.assertFalse((release / pr.COG).exists())
        self.assertFalse((release / (pr.RAW + "_layers")).exists())
        self.assertEqual(len(list(release.rglob("*.parquet"))), 2)


if __name__ == "__main__":
    unittest.main()
