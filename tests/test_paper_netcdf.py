#!/usr/bin/env python3
# ==============================================================================
#  Exercise private NetCDF organisation with small fabricated ocean fields
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Synthetic data only.
#
#  PAPER_NODE_TABLE=/path/to/step-16-grit-nodes.csv python3 -IB tests/test_paper_netcdf.py -v
#  Use local planner evidence, NumPy and netCDF4. No scientific workers.
#  Print results and remove only the temporary fixture directories on exit.
# ==============================================================================

"""Use independent expected names, masks and values for real file readback."""

from datetime import date
from hashlib import sha256
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

try:
    import netCDF4 as nc
    import numpy as np
except ImportError:
    raise unittest.SkipTest("NetCDF readback requires netCDF4 and NumPy")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ocean_pipeline as paper
from lib import paper_netcdf as writer


# ==============================================================================
#  1. Include a packed zero, a missing cell, an exact cutoff and a deeper level
# ==============================================================================

RAW = "IPSL-CM6A-LR/r1i1p1f1/ssp245/so/0p05/2050-2060"
CURATED = "future/IPSL-CM6A-LR/r1i1p1f1/ssp245/so/2050-2060/0p05"
NAME = "ipcc_esgf_IPSL-CM6A-LR_ssp245_r1i1p1f1_to_glorys_so_downscaled_2050-2060_grid_0p05_global"
HEIGHT = "baseline/zos/0p05/glorys12v1_zos_clim_2006-2014.nc"
COUNT = ("future/ensemble/model_count/ssp245/so/2050-2060/0p05/"
         "ocean_downscaling_ensemble_model_count_so_ssp245_2050-2060_0p05.nc")
LEVELS = [0.51234, 600, 601.5]
LAT = [0.05, 0]
LON = [150, 150.05, 150.10]


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def axes(ds, surface=False):
    for name, values, units in (("lat", LAT, "degrees_north"), ("lon", LON, "degrees_east"),
                                ("depth", LEVELS, "m")):
        if surface and name == "depth":
            continue
        ds.createDimension(name, len(values))
        var = ds.createVariable(name, "f8", (name,))
        var[:] = values
        var.units = units
        if name == "depth":
            var.positive = "down"


def fixture(path, field, *, floating=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    surface = field == "zos"
    with nc.Dataset(path, "w") as ds:
        ds.history = "synthetic original"
        ds.createDimension("time", 1)
        ds.createDimension("bnds", 2)
        axes(ds, surface)
        year, stop, days = (2006, 2014, 3286) if surface else (2050, 2060, 4017)
        ds.climatology_window_start = f"{year}-01-01"
        ds.climatology_window_end = f"{stop}-12-31"
        t = ds.createVariable("time", "i4", ("time",))
        t.calendar = "proleptic_gregorian"
        t.units = f"days since {year}-01-01"
        t.climatology = "time_bnds"
        t[:] = days // 2
        bounds = ds.createVariable("time_bnds", "i4", ("time", "bnds"))
        bounds[:] = [[0, days]]
        bounds.units = t.units
        bounds.calendar = t.calendar
        dims = ("time", "lat", "lon") if surface else ("time", "depth", "lat", "lon")
        data = ds.createVariable(field, "f4" if floating else "i2", dims,
                                 fill_value=np.nan if floating else -999)
        data.units = {"so": "0.001", "zos": "m", "model_count": "1"}[field]
        if floating:
            data[:] = np.arange(data.size, dtype="f4").reshape(data.shape)
            data[..., 0, 1] = np.nan
        elif field == "model_count":
            data[:] = [[[0, 0, 2], [1, 4, 5]]] * 3
        else:
            data.scale_factor = 0.125
            data.add_offset = 0.0
            data.set_auto_maskandscale(False)
            raw = np.arange(data.size, dtype="i2").reshape(data.shape)
            raw[..., 0, 1] = -999
            data[:] = raw


class NetCDF(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if "PAPER_NODE_TABLE" not in os.environ:
            raise unittest.SkipTest("Select the saved Step 16 node evidence")
        cls.table = Path(os.environ["PAPER_NODE_TABLE"])
        cls.local = paper.evidence(cls.table)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "input"
        self.work = self.root / "attempt"
        self.listing = self.root / "input.json"
        self.items = []
        self.salt = self.source / CURATED / (NAME + ".nc")
        self.add(self.salt, "so")

    def add(self, path, field):
        fixture(path, field)
        row = dict(variable="so", model="IPSL-CM6A-LR", member="r1i1p1f1", scenario="ssp245",
                   window="2050-2060", grid="0p05", period="whole", units="0.001",
                   role="full_depth", native_depths_m=LEVELS, mask_sha256=None,
                   sha256=digest(path), validation_sha256=sha256(field.encode()).hexdigest())
        if field == "zos":
            row.update(variable="zos", units="m", role="surface", native_depths_m=[],
                       model="baseline", member="baseline", scenario="baseline", window="2006-2014")
        if field == "model_count":
            row.update(model="ensemble", member=field, units="1")
        self.items.append(row)

    def pin(self):
        self.listing.write_text(json.dumps(dict(generation="fixture", sources=self.items,
                                                decision="approved_for_offline_planning")))
        self.listing.chmod(0o600)
        return digest(self.listing)

    def run_private(self, **kwargs):
        return writer.organise(self.local, self.source, self.listing, self.pin(), self.work, **kwargs)

    def rejected(self, **kwargs):
        with self.assertRaises((ValueError, OSError)):
            self.run_private(**kwargs)
        self.assertFalse((self.work / "netcdf-review.json").exists())


# ==============================================================================
#  2. Read independently from each tree, including scalar coordinates and masks
# ==============================================================================

    def test_curated_cli(self):
        self.add(self.source / HEIGHT, "zos")
        before = self.salt.read_bytes()
        result = subprocess.check_output([
            sys.executable, "-IB", ROOT / "scripts/ocean_pipeline.py", "netcdf",
            "--source-root", self.source, "--source-list", self.listing,
            "--source-sha256", self.pin(), "--node-table", self.table, "--destination", self.work,
        ], cwd=self.root, text=True, timeout=20)
        report = json.loads(result)
        self.assertEqual((report["originals"], report["slices"]), (2, 3))
        self.assertFalse(report["publish"] or report["scientific_approval"])
        self.assertEqual(report["sha256"], digest(self.work / "netcdf-review.json"))
        self.assertEqual(self.work.stat().st_mode & 0o077, 0)
        full = self.work / "ocean_downscaling_products"
        slices = self.work / "ocean_downscaling_products_depths"
        self.assertEqual(before, self.salt.read_bytes())
        copy = full / CURATED / (NAME + ".nc")
        self.assertEqual(copy.read_bytes(), before)
        self.assertFalse(copy.samefile(self.salt))
        for root in (full, slices):
            self.assertEqual((root / HEIGHT).read_bytes(), (self.source / HEIGHT).read_bytes())
        self.assertEqual(len(list(slices.rglob("*.nc"))), 3)
        for i, token in enumerate(("0000p512m", "0600p000m")):
            with nc.Dataset(slices / CURATED / f"{NAME}_depth_{token}.nc") as out:
                self.assertEqual(out["depth"].dimensions, ())
                self.assertEqual(float(out["depth"][...]), LEVELS[i])
                self.assertEqual(out["depth"].positive, "down")
                self.assertEqual(out["so"].dimensions, ("time", "lat", "lon"))
                self.assertEqual(out["so"].coordinates, "depth")
                self.assertEqual(out.history, "synthetic original")
                self.assertEqual(out["so"].units, "0.001")
                self.assertEqual(out["time"].climatology, "time_bnds")
                np.testing.assert_array_equal(out["lat"][:], LAT)
                np.testing.assert_array_equal(out["lon"][:], LON)
                np.testing.assert_array_equal(out["time_bnds"][:], [[0, 4017]])
                data = out["so"][0]
                np.testing.assert_array_equal(data.mask, [[False, True, False], [False] * 3])
                np.testing.assert_array_equal(data.compressed(), (np.array([0, 2, 3, 4, 5]) + 6*i) / 8)
        with self.assertRaises(FileExistsError):
            self.run_private()

    def test_downscaled_month_and_missing_bound_units(self):
        name = NAME.replace("_downscaled_", "_month_07_downscaled_") + ".nc"
        self.source = self.root / "raw"
        raw = self.source / RAW / "monthly" / name
        raw.parent.mkdir(parents=True)
        shutil.copyfile(self.salt, raw)
        with nc.Dataset(raw, "r+") as ds:
            ds.climatology_window_start = "2050-07-01"
            ds.climatology_window_end = "2060-07-31"
            ds.climatology_product_type = "monthly"
            ds.climatology_month = 7
            ds.climatology_selected_timesteps = 11
            ds["time"].units = "days since 2050-07-01"
            ds["time_bnds"].delncattr("units")
            ds["time_bnds"][:] = [[0, 3683]]
            ds["time"][:] = 1841
        self.items[0].update(period="07", sha256=digest(raw))
        self.run_private(layout="downscaled")
        target = self.work / "ocean_downscaling_products" / CURATED / "monthly" / name
        self.assertEqual(target.read_bytes(), raw.read_bytes())
        receipt = json.loads((self.work / "netcdf-review.json").read_text())
        self.assertEqual(receipt["originals"][0]["group"], "103")
        self.assertEqual(receipt["viewer_paths"], [])

    def test_seasonal_float_nan_and_depth_bounds(self):
        name = NAME.replace("_downscaled_", "_season_DJF_downscaled_") + ".nc"
        path = self.source / CURATED / "seasonal" / name
        path.parent.mkdir()
        self.salt.rename(path)
        fixture(path, "so", floating=True)
        with nc.Dataset(path, "r+") as ds:
            ds.climatology_product_type = "seasonal"
            ds.climatology_season = "DJF"
            ds.climatology_season_years = 11
            ds.climatology_weighting = "fixture"
            ds.climatology_selected_timesteps = 33
            ds.climatology_window_start = "2049-12-01"
            ds.climatology_window_end = "2060-02-29"
            last = (date(2060, 2, 29) - date(2049, 12, 1)).days
            for name in ("time", "time_bnds"):
                ds[name].units = "days since 2049-12-01"
            ds["time"][:] = last // 2
            ds["time_bnds"][:] = [[0, last]]
            ds["depth"].bounds = "depth_bnds"
            bounds = ds.createVariable("depth_bnds", "f8", ("depth", "bnds"))
            bounds[:] = [[0, 1], [599, 601], [601, 602]]
        self.items[0].update(period="DJF", sha256=digest(path))
        self.run_private()
        report = json.loads((self.work / "netcdf-review.json").read_text())
        self.assertEqual(report["originals"][0]["group"], "13")
        self.assertFalse(report["viewer_paths"])
        out = self.work / "ocean_downscaling_products_depths" / report["originals"][0]["slices"][0]["netcdf"]
        with nc.Dataset(out) as ds:
            self.assertTrue(ds["so"][:].mask[0, 0, 1])
            self.assertEqual(ds["so"][0, 0, 0], 0)
            np.testing.assert_array_equal(ds["depth_bnds"][:], [0, 1])
            self.assertEqual(ds.climatology_window_start, "2049-12-01")

    def test_count_and_wet_mask(self):
        self.add(self.source / COUNT, "model_count")
        masks = self.root / "masks"
        masks.mkdir()
        path = self.root / "mask.nc"
        with nc.Dataset(path, "w") as ds:
            axes(ds)
            wet = ds.createVariable("wet", "i1", ("depth", "lat", "lon"))
            wet[:] = 1
            wet[:, 0, 0] = 0
        pin = digest(path)
        path.rename(masks / (pin + ".nc"))
        self.items[-1]["mask_sha256"] = pin
        self.rejected()
        self.run_private(mask_root=masks)
        self.assertEqual(pin, digest(self.work / "masks" / (pin + ".nc")))
        counts = self.work / "ocean_downscaling_products_depths" / COUNT.replace(".nc", "_depth_0000p512m.nc")
        with nc.Dataset(counts) as ds:
            np.testing.assert_array_equal(ds["model_count"][0], [[0, 0, 2], [1, 4, 5]])
        for column, value in ((0, 1), (1, 6)):
            with nc.Dataset(self.source / COUNT, "r+") as ds:
                ds["model_count"][0, 0, 0, 0] = 0
                ds["model_count"][0, 0, 0, column] = value
            self.items[-1]["sha256"] = digest(self.source / COUNT)
            self.work = self.root / f"invalid-{column}"
            self.rejected(mask_root=masks)


# ==============================================================================
#  3. Withhold the review record on input, output or destination conflicts
# ==============================================================================

    def test_metadata_conflicts(self):
        for i, (var, key, value) in enumerate([
            ("depth", "positive", "up"), ("depth", "units", "cm"),
            ("so", "units", None), ("so", "cell_methods", "depth: mean"),
            ("time_bnds", "units", "days since 2055-07-02"), ("time", "calendar", "360_day"),
            ("lat", "units", "radians"), (None, "depth_bin_label", "epipelagic"),
            (None, "climatology_month", 7), (None, "source_id", "wrong"),
        ]):
            with self.subTest(key=key):
                self.work = self.root / str(i)
                fixture(self.salt, "so")
                with nc.Dataset(self.salt, "r+") as ds:
                    target = ds if var is None else ds[var]
                    if value is None:
                        target.delncattr(key)
                    else:
                        target.setncattr(key, value)
                self.items[0]["sha256"] = digest(self.salt)
                self.rejected()

    def test_unlisted_deeper_level(self):
        self.items[0]["native_depths_m"] = LEVELS[:2]
        self.rejected()

    def test_output_guard_and_stale_source(self):
        self.work = self.source / "attempt"
        self.rejected()
        self.assertFalse(self.work.exists())
        self.work = self.root / "attempt"
        with patch.dict(os.environ, DRY_RUN="yes"):
            self.rejected()
        self.assertFalse(self.work.exists())
        self.salt.write_bytes(b"wrong")
        self.rejected()
        self.assertFalse(self.work.exists())

    def test_changed_slice_on_readback(self):
        write = writer.write_level

        def corrupt(*args):
            write(*args)
            with nc.Dataset(args[1], "r+") as ds:
                ds["so"][0, 0, 1] = 0

        with patch.object(writer, "write_level", corrupt):
            self.rejected()

    def test_source_changed_during_attempt(self):
        extract = writer.extract

        def changed(*args):
            extract(*args)
            self.salt.write_bytes(b"unexpected change")

        with patch.object(writer, "extract", changed):
            self.rejected()


if __name__ == "__main__":
    unittest.main()
