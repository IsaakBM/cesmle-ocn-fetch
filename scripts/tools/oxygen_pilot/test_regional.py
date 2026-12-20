"""Tiny offline fixture with production spacing. Never calls Slurm or connects to GRIT."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np
import xarray as xr

import regional as r

REGION = (-82, -80, -2, 0)


def fixture(sb5, *, extra_depth=False):
    for i, (relative, path, name, window, rate) in enumerate(r.sources(sb5)):
        path.parent.mkdir(parents=True, exist_ok=True)
        axes = r.axes(REGION, rate)
        # Extra cells mimic global origins and exercise coordinate slicing.
        lon = np.r_[axes["lon"][0]-1/rate, axes["lon"], axes["lon"][-1]+1/rate]+1e-12
        lat = np.r_[axes["lat"][0]-1/rate, axes["lat"], axes["lat"][-1]+1/rate]+1e-12
        depth = np.array([.494, 55., 318., 5700.], dtype="f4")
        if extra_depth:
            depth = np.insert(depth, 3, 2500.)
        units = "degrees_C" if name == "thetao" else ("mol m-3" if rate == 1 else "mmol m-3")
        data = np.full((1, len(depth), len(lat), len(lon)), 10., dtype="f4")
        if rate == 1:
            data[:] = .1 if window == r.HIST else .01*(i//2)
            data[:, :, :, lon > -81.5] = np.nan
            data[:, 2, :, :] = .06 if window == r.HIST else .08
            if window == r.HIST:
                data[:, 2, 2, 2] = np.nan
        elif name == "o2":
            data[:, 0] = np.nan
        data[:, :, :, lon > -79.95] = np.nan
        data[:, -1] = np.nan
        start, end = window.split("-")
        bounds = np.array([[start+"-01-01", end+"-12-31"]], dtype="datetime64[s]")
        time = [np.datetime64("2010-07-02" if window == r.HIST else "2095-07-02", "s")]
        ds = xr.Dataset({name: (r.DIMS, data, dict(units=units)),
                         "time_bnds": (("time", "bnds"), bounds)},
                        coords=dict(time=("time", time, dict(climatology="time_bnds")),
                                    depth=("depth", depth, dict(units="m", positive="down", axis="Z")),
                                    lat=("lat", lat, dict(units="degrees_north")),
                                    lon=("lon", lon, dict(units="degrees_east"))))
        ds.to_netcdf(path, encoding={k: dict(units="days since 1950-01-01") for k in ("time", "time_bnds")})


class RegionalTest(unittest.TestCase):
    def test_array(self):
        rows = [f"{r.ARRAY}_{i}|pilot245|COMPLETED|0:0" for i in range(12)]
        good = "\n".join(rows)
        own = f"43|o2-regional|RUNNING|{r.NODE}|"
        r.check_separation(good, own, "43")
        for bad in ("", "\n".join(rows[1:]), good.replace("0:0", "1:0", 1),
                    good.replace("COMPLETED", "RUNNING", 1), good.replace("COMPLETED", "FAILED", 1),
                    good.replace("_11", "_[5-11%2]"), good.replace("_10", "_11")):
            with self.assertRaises(ValueError):
                r.check_separation(bad, own, "43")
        with mock.patch.dict(r.os.environ, {}, clear=True), self.assertRaises(ValueError):
            r.check_allocation()
        active = good.replace("COMPLETED", "RUNNING", 1).replace("COMPLETED", "PENDING", 1)
        queue = (own + f"\n{r.ARRAY}_0|pilot245|RUNNING|hpc-07.grit.ucsb.edu|{r.NODE}"
                 + f"\n{r.ARRAY}_1|pilot245|PENDING||hpc-01,{r.NODE}")
        r.check_separation(active, queue, "43")
        for unsafe in (queue.replace("hpc-07", "hpc-13"), queue.replace("hpc-13", "hpc-08", 1),
                       queue.replace("hpc-01,"+r.NODE, "hpc-01"), queue+"\n44|seasonal|PENDING||",
                       queue.replace("43|", "42|"), queue+"\n45|o2-regional|PENDING||"):
            with self.assertRaises(ValueError):
                r.check_separation(active, unsafe, "43")

    def test_support_pilot(self):
        import netCDF4 as nc
        with tempfile.TemporaryDirectory() as tmp:
            root, sb5 = Path(tmp)/"run", Path(tmp)/"data"
            root.mkdir()
            fixture(sb5, extra_depth=True)
            for relative, path, name, window, rate in r.sources(sb5):
                with nc.Dataset(path, "r+") as ds:
                    a = ds[name]
                    if rate == 1:
                        a[:, 0] = np.ma.masked
                        # Give the two deep contributors a complete shallow
                        # layer. Otherwise a coastal column can legitimately
                        # copy level 3 up to level 2, then seed lateral fills.
                        if relative.startswith(("CNRM", "IPSL")):
                            a[:, 1] = .1
                        # Only CNRM supports level 2, with a genuine zero change.
                        a[:, 2] = 0. if relative.startswith("CNRM") else np.ma.masked
                        # Exactly two contributors with different projections.
                        if relative.startswith(("CNRM", "IPSL")):
                            a[:, 3] = .1 if window == r.HIST or relative.startswith("CNRM") else .11
                        else:
                            a[:, 3] = np.ma.masked
                    else:
                        a[:, 0] = a[:, 1]
                        a[:, 4] = a[:, 1]
            r.run(sb5, root, REGION, 5, support_pilot=True)
            for res in ("0p05", "0p25"):
                with (root/f"comparison-{res}.csv").open() as f:
                    rows = list(csv.DictReader(f))
                for row, n in zip(rows, (5, 5, 1, 2, 0), strict=True):
                    self.assertGreater(int(row["wet"]), 0)
                    self.assertEqual(row["wet"], row[f"n{n}"])
                folder = root/"products/future/ensemble"
                for kind, minimum in (("model_count", 0), ("model_mean", 1), ("model_sd", 2)):
                    path, = (folder/kind/r.SCENARIO/"o2"/r.WINDOW/res).glob("*.nc")
                    with nc.Dataset(path) as ds:
                        v = ds["model_count" if minimum == 0 else "o2"]
                        self.assertEqual(v.oxygen_ensemble_support, "exclude_missing_change")
                        self.assertEqual(v.minimum_contributing_models, minimum)
                        if minimum:
                            self.assertEqual(v[0, 4].count(), 0)
                            self.assertEqual(v[0, 2].count() == 0, minimum == 2)
                            if minimum == 1:
                                np.testing.assert_allclose(v[0, 2].compressed(), 10.)
                            expected = 15. if minimum == 1 else np.sqrt(50.)
                            np.testing.assert_allclose(v[0, 3].compressed(), expected, atol=2e-5)
            # The worker must not silently reuse an old count product.
            r.ensemble(root, "0p25")
            cached, = (folder/"model_count"/r.SCENARIO/"o2"/r.WINDOW/"0p25").glob("*.nc")
            with nc.Dataset(cached, "r+") as ds:
                ds["model_count"].delncattr("oxygen_ensemble_support")
            with self.assertRaisesRegex(RuntimeError, "predates missing-change exclusion"):
                r.ensemble(root, "0p25")
            # Reject stale members even when the ensemble files already exist.
            import support
            member = support.member_file(root, r.MODELS[0], "0p05")
            with nc.Dataset(member, "r+") as ds:
                ds["o2"].delncattr("oxygen_ensemble_support")
            with self.assertRaisesRegex(RuntimeError, "missing-change exclusion"):
                r.ensemble(root, "0p05")
            with (root/"donors.csv").open() as f:
                rows = list(csv.DictReader(f))
            for row in rows[::5]:
                self.assertEqual(int(row["vertical"])+int(row["propagated"]), int(row["wet"]))
                self.assertEqual(int(row["native_paired"]), 0)
                self.assertEqual(int(row["direct"]), 0)
                self.assertEqual(float(row["donor_median"]), 55.)

    def test_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/"output"
            root.mkdir()
            sb5 = Path(tmp)/"sources"
            fixture(sb5)
            with self.assertRaisesRegex(ValueError, "Dimensions"):
                r.inventory(sb5, REGION)
            r.run(sb5, root, REGION, 4)
            with (root/"by_depth.csv").open() as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 5*4*2)
            self.assertTrue(any(int(row["filled_change"] or 0) for row in rows))
            self.assertTrue(any(int(row["top_filled"] or 0) for row in rows))
            self.assertTrue(any(int(row["raw_negative"] or 0) for row in rows))
            self.assertTrue(all(int(row["valid"]) == 0 for row in rows if float(row["depth_m"]) == 5700))
            result = json.loads((root/"summary.json").read_text())
            self.assertFalse(result["review_fallback"])
            for model in result["models"].values():
                self.assertEqual(model["padded_counts"]["UNPAIRED MODEL CELLS"], 1)
            next(r.sources(sb5))[1].unlink()
            with self.assertRaises(FileNotFoundError):
                r.inventory(sb5, REGION, 4)


if __name__ == "__main__":
    unittest.main()
