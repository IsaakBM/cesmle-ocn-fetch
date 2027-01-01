#!/usr/bin/env python3
# ==============================================================================
#  Verify real derivatives from synthetic Step 2 NetCDF files
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. No remote inputs, job calls or viewer access.
#
#  PAPER_NODE_TABLE=/path/to/step-16-grit-nodes.csv python3 -IB tests/test_paper_derivatives.py -v
#  Read local pins. Write only disposable fixtures. Print test results.
# ==============================================================================

"""Read stored pixels and individual table features independently of the writer."""

import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_paper_netcdf as fixtures

try:
    from osgeo import gdal, ogr, osr
    from osgeo_utils.samples import validate_cloud_optimized_geotiff
except ImportError:
    raise unittest.SkipTest("Derivative tests require GDAL Python bindings")

from lib import paper_derivatives as delivery
from lib import paper_formats as formats


# ==============================================================================
#  1. Reuse the private NetCDF fixtures and specify independent expectations
# ==============================================================================

nc = fixtures.nc
np = fixtures.np
digest = fixtures.digest
SALT = Path(fixtures.CURATED, fixtures.NAME + "_depth_0000p512m")
TIFF = "ocean_downscaling_products_depths_geotiff"
TABLE = "ocean_downscaling_products_depths_parquet"
SAMPLE = "ocean_downscaling_sample_products_geotiff"
COG = "ocean_downscaling_sample_products_cog"


def rows(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def snapshot(root):
    return {p: (p.stat().st_mtime_ns, digest(p)) for p in root.rglob("*") if p.is_file()}


def sample_rows(path):
    """Read tiny fixtures with OGR when present, including PyArrow-written files."""
    if gdal.GetDriverByName("Parquet") is not None:
        with gdal.OpenEx(str(path), gdal.OF_VECTOR) as ds:
            return [feature.items() for feature in ds.GetLayer()]
    with path.open("rb") as stream, formats.pq.ParquetFile(stream) as reader:
        return reader.read().to_pylist()


class Derivatives(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.NetCDF.setUpClass()
        try:
            formats.check_drivers()
        except ValueError as exc:
            raise unittest.SkipTest(str(exc)) from exc

    def setUp(self):
        self.case = fixtures.NetCDF()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.out = self.case.root / "derivatives"

    def prepare(self, **kwargs):
        f = self.case
        report = f.run_private(**kwargs)
        self.args = dict(netcdf_root=f.work, source_list=f.listing, source_sha256=digest(f.listing),
                         review_sha256=report["sha256"], destination=self.out)

    def export(self):
        return delivery.export(self.case.local, **self.args)

    def reject(self):
        with self.assertRaises((ValueError, OSError, RuntimeError)):
            self.export()
        self.assertFalse((self.out / "derivative-review.json").exists())

    def test_cli_and_independent_formats(self):
        f = self.case
        f.add(f.source / fixtures.HEIGHT, "zos")
        self.prepare()
        before = snapshot(f.root)
        cmd = [sys.executable, "-IB", fixtures.ROOT / "scripts/ocean_pipeline.py", "derivatives",
               "--node-table", f.table]
        for key, value in self.args.items():
            cmd.extend(["--" + key.replace("_", "-"), value])
        report = json.loads(subprocess.check_output(cmd, cwd=f.root, text=True, timeout=30))
        self.assertEqual((report["slices"], report["viewer"]), (3, 3))
        self.assertFalse(report["publish"] or report["production_enabled"] or report["scientific_approval"])
        self.assertEqual({p: v for p, v in snapshot(f.root).items() if self.out not in p.parents}, before)
        record = json.loads(Path(report["review"]).read_text())
        self.assertEqual(len(record["manifests"]), 6)
        self.assertEqual(record["parquet"], formats.table_engine())
        for path, pin in record["manifests"].items():
            self.assertEqual(digest(self.out / path), pin)
        for tree in (SAMPLE, COG):
            folder = self.out / tree / "manifests"
            manifest = folder / "geotiff_manifest.csv"
            self.assertEqual(manifest.read_bytes(), (folder / "depths_geotiff_manifest.csv").read_bytes())
            self.assertEqual({r["staged_relative_path"] for r in rows(manifest)}, set(record["viewer_paths"]))
            for row in rows(manifest):
                self.assertEqual(row["sha256"], digest(self.out / row["staged_file"]))
                self.assertEqual(row["slice_sha256"], digest(f.work / row["source_file"]))
        rel = SALT.with_suffix(".tif")
        self.assertEqual(digest(self.out / TIFF / rel), digest(self.out / SAMPLE / "depths" / rel))
        with gdal.ExceptionMgr(), osr.ExceptionMgr(), ogr.ExceptionMgr():
            for path in (self.out / TIFF / rel, self.out / COG / "depths" / rel):
                with gdal.Open(str(path)) as ds:
                    if COG in path.parts:
                        self.assertEqual(ds.GetMetadataItem("LAYOUT", "IMAGE_STRUCTURE"), "COG")
                    self.assertEqual(ds.GetSpatialRef().GetAuthorityCode(None), "4326")
                    np.testing.assert_allclose(ds.GetGeoTransform(), [149.975, .05, 0, .075, 0, -.05])
                    self.assertEqual(float(ds.GetMetadataItem("depth")), 0.51234)
                    self.assertEqual(ds.GetMetadataItem("units"), "0.001")
                    self.assertEqual(ds.GetMetadataItem("scale_factor"), "100")
                    # 0.375 and 0.625 exercise ties to even. The zero is data.
                    np.testing.assert_array_equal(ds.ReadAsArray(), [[0, -32768, 25], [38, 50, 62]])
            cells = sample_rows(self.out / TABLE / SALT.with_suffix(".parquet"))
            self.assertEqual([tuple(cell.values()) for cell in cells],
                             [(150, .05, .51234, 0), (150.10, .05, .51234, .25),
                              (150, 0, .51234, .375), (150.05, 0, .51234, .5),
                              (150.10, 0, .51234, .625)])
            path = self.out / TABLE / Path(fixtures.HEIGHT).with_suffix(".parquet")
            self.assertEqual({row["depth"] for row in sample_rows(path)}, {"surface"})
        with self.assertRaises(FileExistsError):
            self.export()

    def test_counts_with_wet_and_dry_zeros(self):
        f = self.case
        f.add(f.source / fixtures.COUNT, "model_count")
        masks = f.root / "masks"
        masks.mkdir()
        mask = f.root / "wet.nc"
        with nc.Dataset(mask, "w") as ds:
            fixtures.axes(ds)
            wet = ds.createVariable("wet", "i1", ("depth", "lat", "lon"))
            wet[:] = 1
            wet[:, 0, 0] = 0
        pin = digest(mask)
        mask.rename(masks / (pin + ".nc"))
        f.items[-1]["mask_sha256"] = pin
        self.prepare(mask_root=masks)
        result = self.export()
        self.assertEqual((result["slices"], result["viewer"]), (4, 2))
        self.assertEqual(digest(self.out / "masks" / (pin + ".nc")), pin)
        counts = Path(fixtures.COUNT.replace(".nc", "_depth_0000p512m"))
        with gdal.ExceptionMgr(), ogr.ExceptionMgr():
            cells = sample_rows(self.out / TABLE / counts.with_suffix(".parquet"))
            self.assertEqual([(r["wet"], r["model_count_1"]) for r in cells],
                             [(0, 0), (1, 0), (1, 2), (1, 1), (1, 4), (1, 5)])
            with gdal.Open(str(self.out / TIFF / counts.with_suffix(".tif"))) as ds:
                self.assertEqual(ds.GetMetadataItem("scale_factor"), "1")
                np.testing.assert_array_equal(ds.ReadAsArray(), [[0, 0, 2], [1, 4, 5]])
        self.assertFalse(list((self.out / COG).rglob("*model_count*.tif")))

    def test_reversed_axes_batches_and_empty_level(self):
        f = self.case
        with nc.Dataset(f.salt, "r+") as ds:
            ds["lat"][:] = fixtures.LAT[::-1]
            ds["lon"][:] = fixtures.LON[::-1]
            ds["so"][0, 1] = np.ma.masked
            ds["so"][0, 0, 1, 1] = 400
        f.items[0]["sha256"] = digest(f.salt)
        self.prepare()
        with patch.object(formats, "BATCH", 3):
            self.export()
        with gdal.ExceptionMgr(), gdal.Open(str(self.out / TIFF / SALT.with_suffix(".tif"))) as ds:
            np.testing.assert_array_equal(ds.ReadAsArray(), [[62, 40000, 38], [25, -2147483648, 0]])
        table = rows(self.out / TABLE / "parquet_manifest.csv")
        self.assertEqual([r["valid_cells"] for r in table], ["5", "0"])

    def test_no_parquet_engine_stops_before_reservation(self):
        self.prepare()
        lookup = gdal.GetDriverByName
        with patch.object(formats, "pa", None), patch.object(
                gdal, "GetDriverByName", lambda name: None if name == "Parquet" else lookup(name)):
            with self.assertRaisesRegex(ValueError, "Parquet"):
                self.export()
        self.assertFalse(self.out.exists())

    @unittest.skipUnless(formats.pa is not None, "Requires PyArrow")
    def test_native_arrow_without_gdal_parquet(self):
        f = self.case
        f.add(f.source / fixtures.HEIGHT, "zos")
        self.prepare()
        lookup = gdal.GetDriverByName
        original_open = gdal.OpenEx

        def raster_only(path, *args, **kwargs):
            if str(path).endswith(".parquet"):
                self.fail("Unexpected GDAL Parquet reader")
            return original_open(path, *args, **kwargs)

        with patch.object(gdal, "GetDriverByName", lambda n: None if n == "Parquet" else lookup(n)), \
                patch.object(gdal, "OpenEx", raster_only):
            result = self.export()
            self.assertEqual(json.loads(Path(result["review"]).read_text())["parquet"]["name"],
                             "pyarrow")
            path = self.out / TABLE / SALT.with_suffix(".parquet")
            with path.open("rb") as stream, formats.pq.ParquetFile(stream) as reader:
                self.assertEqual(reader.metadata.row_group(0).column(0).compression, "ZSTD")
                self.assertEqual(reader.read().column(2).to_pylist(), [0.51234] * 5)
                self.assertEqual(reader.read().column(3).to_pylist(), [0, .25, .375, .5, .625])
            surface = self.out / TABLE / Path(fixtures.HEIGHT).with_suffix(".parquet")
            self.assertEqual({row["depth"] for row in sample_rows(surface)}, {"surface"})

    def test_month_has_no_viewer_paths(self):
        f = self.case
        name = fixtures.NAME.replace("_downscaled_", "_month_07_downscaled_") + ".nc"
        path = f.salt.parent / "monthly" / name
        path.parent.mkdir()
        f.salt.rename(path)
        with nc.Dataset(path, "r+") as ds:
            ds.climatology_window_start = "2050-07-01"
            ds.climatology_window_end = "2060-07-31"
            ds.climatology_product_type = "monthly"
            ds.climatology_month = 7
            ds.climatology_selected_timesteps = 11
            ds["time"].units = ds["time_bnds"].units = "days since 2050-07-01"
            ds["time_bnds"][:] = [[0, 3683]]
            ds["time"][:] = 1841
        f.items[0].update(period="07", sha256=digest(path))
        self.prepare()
        self.assertEqual(self.export()["viewer"], 0)
        for name in (SAMPLE, COG):
            self.assertEqual(rows(self.out / name / "manifests/geotiff_manifest.csv"), [])
            self.assertFalse(list((self.out / name).rglob("*.tif")))

    def test_overviews_and_multiple_parquet_groups(self):
        # More than 65,536 valid cells. Rows cross the Arrow batch boundary.
        f = self.case
        with patch.object(fixtures, "LAT", np.arange(259) / 20), \
                patch.object(fixtures, "LON", np.arange(261) / 20):
            fixtures.fixture(f.salt, "so", floating=True)
        with nc.Dataset(f.salt, "r+") as ds:
            ds["so"][:] = ds["so"][:] % 37
        f.items[0]["sha256"] = digest(f.salt)
        self.prepare()
        self.export()
        with gdal.ExceptionMgr():
            path = self.out / COG / "depths" / SALT.with_suffix(".tif")
            with gdal.Open(str(path)) as ds:
                self.assertGreater(ds.GetRasterBand(1).GetOverviewCount(), 0)
        manifest = rows(self.out / TABLE / "parquet_manifest.csv")
        self.assertEqual([int(r["valid_cells"]) for r in manifest], [259 * 261 - 1] * 2)


# ==============================================================================
#  2. Reject changed evidence, output corruption and unsafe destinations
# ==============================================================================

    def test_reject_tampered_selection_even_with_new_review_digest(self):
        self.prepare()
        path = self.case.work / "netcdf-review.json"
        record = json.loads(path.read_text())
        record["originals"][0]["slices"][0]["geotiff"] = "../outside_layer_001.tif"
        path.write_text(json.dumps(record))
        self.args["review_sha256"] = digest(path)
        self.reject()
        self.assertFalse(self.out.exists())

    def test_previews_cannot_write_and_declared_sources_must_match(self):
        self.prepare()
        with patch.dict(os.environ, DRY_RUN="yes"):
            self.reject()
        part = next((self.case.work / "ocean_downscaling_products_depths").rglob("*.nc"))
        data = part.read_bytes()
        before = part.stat()
        part.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        os.utime(part, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.reject()
        self.assertFalse(self.out.exists())

    def test_mixed_tree(self):
        self.prepare()
        (self.case.work / "pelagic").mkdir()
        self.reject()
        self.assertFalse(self.out.exists())

    def test_table_with_valid_schema_but_wrong_cells(self):
        self.prepare()
        write = formats.write_table

        def shifted(ds, path, info, wet, index):
            original = formats.coordinates
            x, y = original(ds)
            with patch.object(formats, "coordinates", return_value=(x + 0.05, y)):
                write(ds, path, info, wet, index)

        with patch.object(formats, "write_table", shifted):
            with self.assertRaisesRegex(ValueError, "Changed Parquet x"):
                self.export()
        self.assertFalse((self.out / "derivative-review.json").exists())

    def test_injected_failures_cannot_seal(self):
        self.prepare()
        for name in ("write_raster", "write_table", "write_cog", "manifest"):
            module = delivery if name == "manifest" else formats
            original = getattr(module, name)

            def faulty(*args):
                if name == "write_cog":
                    # A small tiled source TIFF can itself satisfy the COG layout.
                    with gdal.Translate(str(args[1]), str(args[0]), format="GTiff",
                                        creationOptions=["TILED=NO"]) as invalid:
                        self.assertFalse(invalid.GetRasterBand(1).GetBlockSize() == [256, 256])
                    return
                original(*args)
                if name == "manifest":
                    with args[0].open("a") as stream:
                        stream.write("extra,row\n")
                elif name == "write_raster":
                    with gdal.Open(str(args[1]), gdal.GA_Update) as raster:
                        raster.GetRasterBand(1).WriteArray(np.array([[17]], dtype="int16"))
                else:
                    args[1].write_bytes(b"invalid parquet")

            with self.subTest(name=name), patch.object(module, name, faulty):
                self.out = self.args["destination"] = self.case.root / name
                self.reject()


if __name__ == "__main__":
    unittest.main()
