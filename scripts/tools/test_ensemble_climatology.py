#!/usr/bin/env python3
"""Offline integration tests for curated oxygen ensembles. Uses real CDO and tiny NetCDFs."""
import calendar
import datetime as dt
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import netCDF4 as nc
import numpy as np
import xarray as xr

TOOLS = Path(__file__).resolve().parent
BUILD = TOOLS / "build_ocean_downscaling_ensemble_products.sh"
ORGANIZE = TOOLS / "organize_ocean_downscaling_products.sh"
WINDOW = "2090-2100"
GRIDS = {"0p05": 0.05, "0p25": 0.25}
SEASONS = {"DJF": (12, 2), "MAM": (3, 5), "JJA": (6, 8), "SON": (9, 11)}
MONTHS = [f"{m:02d}" for m in range(1, 13)]


def dates(token):
    first, last = SEASONS[token] if token in SEASONS else (int(token), int(token))
    start = dt.date(2089 if token == "DJF" else 2090, first, 1)
    end = dt.date(2100, last, calendar.monthrange(2100, last)[1])
    return start, end


def member(path, offset, step, token):
    start, end = dates(token) if token else (dt.date(2090, 1, 1), dt.date(2100, 12, 31))
    mid = start + (end - start) // 2
    attrs = dict(climatology_window_start=str(start), climatology_window_end=str(end))
    if token in SEASONS:
        attrs.update(climatology_product_type="seasonal", climatology_season=token,
                     climatology_season_years="11", climatology_selected_timesteps="33",
                     climatology_weighting="source-calendar month lengths")
    elif token:
        attrs.update(climatology_product_type="monthly", climatology_month=int(token),
                     climatology_selected_timesteps="11")
    values = np.full((1, 1, 2, 2), mid.month + offset, dtype=float)
    values[..., 0, 0] = np.nan
    if offset:
        values[..., 0, 1] = np.nan
    dims = ("time", "depth", "lat", "lon")
    data = xr.Dataset(
        {"o2": (dims, values, dict(units="mmol m-3", oxygen_transfer_method="limited_fractional_decline",
                                   oxygen_ensemble_support="exclude_missing_change")),
         "o2_fractional_applied": (dims, np.where(np.isnan(values), np.nan, 1.)),
         "time_bnds": (("time", "bnds"), np.array([[start, end]], dtype="datetime64[s]"))},
        coords={"time": ("time", np.array([mid], dtype="datetime64[s]"), {"climatology": "time_bnds"}),
                "depth": ("depth", [1.541], {"units": "m", "positive": "down"}),
                "lat": ("lat", [-10., -10. + step], {"units": "degrees_north"}),
                "lon": ("lon", [-90., -90. + step], {"units": "degrees_east"})}, attrs=attrs)
    path.parent.mkdir(parents=True, exist_ok=True)
    encoding = dict(units="days since 2000-01-01", calendar="proleptic_gregorian")
    data.to_netcdf(path, encoding={k: encoding.copy() for k in ("time", "time_bnds")})


class EnsembleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.products = self.root / "products"
        self.future = self.products / "future"
        self.env = dict(PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"],
                        HOME=os.environ["HOME"], OMP_NUM_THREADS="1", PRODUCT_ROOT=str(self.products),
                        SCENARIO="ssp585", VAR="o2", WINDOW=WINDOW, VALIDATE_INPUT_TIME="fail",
                        RESOLUTION="0p05", DOWNSCALED_ROOT=str(self.root / "source"),
                        ORGANIZE_SCOPE="future", NPROC="2")

    def invoke(self, script=BUILD, fail=None, **options):
        result = subprocess.run(["bash", str(script)], env=dict(self.env, **options), cwd=self.root,
                                text=True, capture_output=True)
        message = result.stdout + result.stderr
        if fail is None:
            self.assertEqual(result.returncode, 0, message)
        else:
            self.assertNotEqual(result.returncode, 0, message)
            self.assertIn(fail, message)
        return message

    def verify(self, path, stat, token):
        start, end = dates(token) if token else (dt.date(2090, 1, 1), dt.date(2100, 12, 31))
        mid = start + (end - start) // 2
        name = "model_count" if stat == "count" else "o2"
        with xr.open_dataset(path, decode_times=False) as raw:
            self.assertEqual(raw.time.climatology, "time_bnds")
            self.assertNotIn("bounds", raw.time.attrs)
            self.assertEqual(raw.time_bnds.dims, ("time", "bnds"))
            self.assertEqual(raw.time.units, raw.time_bnds.units)
            self.assertEqual(raw.time.calendar, raw.time_bnds.calendar)
            self.assertEqual(raw.time.calendar, "proleptic_gregorian")
            self.assertEqual(set(raw.data_vars), {"time_bnds", name})
        with xr.open_dataset(path) as result:
            np.testing.assert_array_equal(result.time.values, np.array([mid], dtype="datetime64[D]"))
            np.testing.assert_array_equal(result.time_bnds.values, np.array([[start, end]], dtype="datetime64[D]"))
            self.assertEqual(result.climatology_window_start, str(start))
            self.assertEqual(result.climatology_window_end, str(end))
            if token in SEASONS:
                self.assertEqual(result.climatology_product_type, "seasonal")
                self.assertEqual(result.climatology_season, token)
                self.assertEqual(int(result.climatology_selected_timesteps), 33)
                self.assertEqual(int(result.climatology_season_years), 11)
                self.assertEqual(result.climatology_weighting, "source-calendar month lengths")
            elif token:
                self.assertEqual(result.climatology_product_type, "monthly")
                self.assertEqual(int(result.climatology_month), int(token))
                self.assertEqual(int(result.climatology_selected_timesteps), 11)
            self.assertEqual(result[name].oxygen_ensemble_support, "exclude_missing_change")
            expected = {"count": [[0, 1], [2, 2]],
                        "mean": [[np.nan, mid.month], [mid.month + 1, mid.month + 1]],
                        "sd": [[np.nan, np.nan], [np.sqrt(2), np.sqrt(2)]]}
            np.testing.assert_allclose(result[name].values.squeeze(), expected[stat], rtol=1e-6)

    def test_all_periods_and_whole_share_one_product_tree(self):
        for mode, field, tokens in [("", "", [""]), ("monthly", "month", MONTHS),
                                    ("seasonal", "season", SEASONS)]:
            settings = dict(CLIMATOLOGY_MODE=mode) if mode else {}
            for res, step in GRIDS.items():
                for model, offset in [("A", 0), ("B", 2)]:
                    folder = self.root / "source" / model / "r1/ssp585/o2" / res / WINDOW / mode
                    for token in tokens:
                        tag = f"_{field}_{token}" if mode else ""
                        member(folder / f"{model}_o2{tag}_downscaled_{WINDOW}_grid_{res}.nc", offset, step, token)
            self.invoke(ORGANIZE, **settings)
            for res in GRIDS:
                self.invoke(RESOLUTION=res, **settings)
                for stat in ("mean", "sd", "count"):
                    folder = self.future / "ensemble" / f"model_{stat}/ssp585/o2" / WINDOW / res / mode
                    self.assertEqual(len(list(folder.glob("*.nc"))), len(tokens))
                    for token in tokens:
                        with self.subTest(res=res, stat=stat, token=token):
                            tag = f"_{field}_{token}" if mode else ""
                            file = folder / f"ocean_downscaling_ensemble_model_{stat}_o2_ssp585{tag}_{WINDOW}_{res}.nc"
                            self.verify(file, stat, token)
                again = self.invoke(RESOLUTION=res, **settings)
                self.assertEqual(again.count("[SKIP]"), len(tokens))
        self.assertEqual(len(list((self.future / "ensemble").rglob("*.nc"))), 102)

    def test_reject_mixed_labels_bounds_and_caches(self):
        self.env.update(CLIMATOLOGY_MODE="seasonal", VALIDATE_INPUT_TIME="off")
        for model in ("A", "B"):
            folder = self.future / model / "r1/ssp585/o2" / WINDOW / "0p05/seasonal"
            for token in SEASONS:
                member(folder / f"o2_season_{token}_downscaled.nc", 0, .05, token)
        djf = folder / "o2_season_DJF_downscaled.nc"
        for bad, key in [("MAM", "climatology_season"), ("01", "climatology_product_type")]:
            member(djf, 0, .05, bad)
            self.invoke(fail=key)
        member(djf, 0, .05, "DJF")
        with nc.Dataset(djf, "r+") as ds:
            ds["time_bnds"][0, 1] -= 1
        self.invoke(fail="time or time_bnds mismatch")
        member(djf, 0, .05, "DJF")
        other = folder / "dup_season_DJF_downscaled.nc"
        shutil.copyfile(djf, other)
        self.invoke(fail="Multiple NetCDF")
        other.unlink()
        self.invoke()
        count, = (self.future / "ensemble/model_count").rglob("*_season_DJF_*.nc")
        with nc.Dataset(count, "r+") as ds:
            ds.climatology_season = "SON"
        self.invoke(fail="climatology_season=DJF")
        with nc.Dataset(count, "r+") as ds:
            ds.climatology_season = "DJF"
            ds["time"][0] += 1
        self.invoke(fail="time or time_bnds mismatch")
        count.unlink()
        self.invoke(fail="Partial ensemble")

    def test_runners_forward_mode_without_submitting(self):
        self.future.mkdir(parents=True)
        bindir = self.root / "bin"
        bindir.mkdir()
        capture = self.root / "captured"
        for tool, body in [("mkdir", "exit 0"),
                           ("sbatch", 'printf "%s\\n" "$@" > "$CAPTURE"; echo 123')]:
            stub = bindir / tool
            stub.write_text("#!/bin/bash\n" + body + "\n")
            stub.chmod(0o755)
        for worker in (ORGANIZE, BUILD):
            runner = TOOLS.parent / "runners/products" / ("run_" + worker.name)
            for mode in ("monthly", "seasonal"):
                self.invoke(runner, PATH=str(bindir) + os.pathsep + self.env["PATH"],
                            CAPTURE=str(capture), CLIMATOLOGY_MODE=mode, ORGANIZE_SCOPES="future",
                            VARS="o2", RESOLUTIONS="0p05", SCENARIOS="ssp585", WINDOWS=WINDOW)
                self.assertIn("CLIMATOLOGY_MODE=" + mode, capture.read_text().replace("'", ""))
                capture.unlink()

    def test_month_mismatch_and_whole_mode_guard(self):
        for model, token in [("A", "01"), ("B", "02")]:
            folder = self.future / model / "r1/ssp585/o2" / WINDOW / "0p05"
            file = folder / "monthly/o2_month_01_downscaled.nc"
            member(file, 0, .05, token)
            shutil.copyfile(file, folder / "flat.nc")
        self.invoke(CLIMATOLOGY_MODE="monthly", fail="climatology_month=1")
        self.invoke(fail="cannot use a period product")
        self.invoke(CLIMATOLOGY_MODE="invalid", fail="CLIMATOLOGY_MODE")


if __name__ == "__main__":
    unittest.main()
