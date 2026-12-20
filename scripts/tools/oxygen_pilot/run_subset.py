"""Offline oxygen pipeline smoke test using cached model samples and baseline tiles."""
import argparse
import os
import sys
from pathlib import Path
import subprocess
import tempfile
import warnings

import numpy as np
import pandas as pd
import xarray as xr

from compare import MODELS

ROOT = Path(__file__).resolve().parents[3]
TOOLS = ROOT / "scripts/tools"
CORE = ROOT / "scripts/core"
TILES = ROOT.parent / "ocean-downscaling-viewer/data/sample_products_cog/depths/baseline"
DIMS = ("time", "depth", "lat", "lon")
WINDOW = "2090-2100"
SCENARIO = "ssp585"
FLAG = "o2_fractional_applied"


def worker(path, log, **options):
    # Never inherit production paths, worker flags or scheduler settings.
    env = dict(PATH=os.environ["PATH"], HOME=os.environ["HOME"], VAR="o2",
               PYTHONDONTWRITEBYTECODE="1", OMP_NUM_THREADS="1")
    for key in ("TMPDIR", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        if key in os.environ:
            env[key] = os.environ[key]
    env.update({k: str(v) for k, v in options.items()})
    with log.open("w") as out:
        result = subprocess.run(["bash", str(path)], cwd=log.parent, env=env,
                                stdout=out, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(log.read_text()[-2500:])


def grid(folder, step, south=-15, height=10):
    path = folder / f"grid_{step}.txt"
    path.write_text(f"gridtype = lonlat\nxfirst = -94\nxinc = {step}\nxsize = {round(15/step)+1}\n"
                    f"yfirst = {south}\nyinc = {step}\nysize = {round(height/step)+1}\n")
    return path


def save(path, name, units, data, depth, lat, lon, date):
    coords = dict(time=[np.datetime64(date, "s")],
                  depth=("depth", depth, dict(units="m", positive="down", axis="Z")),
                  lat=("lat", lat, dict(units="degrees_north", standard_name="latitude")),
                  lon=("lon", lon, dict(units="degrees_east", standard_name="longitude")))
    ds = xr.Dataset({name: (DIMS, data[None], dict(units=units))}, coords=coords)
    ds.to_netcdf(path, encoding={name: dict(_FillValue=-9999., dtype="f4")})


def baseline(folder, depths, fine):
    from osgeo import gdal
    gdal.UseExceptions()

    template = folder / "grid.nc"
    subprocess.run(["cdo", "-s", "-f", "nc4", f"const,0,{fine}", template], check=True)
    with xr.open_dataset(template) as ds:
        lat, lon = ds.lat.values, ds.lon.values
    for name, unit in (("o2", "mmol m-3"), ("thetao", "degrees_C")):
        data = []
        for z in depths:
            token = f"{z:08.3f}".replace(".", "p")
            path, = (TILES/name/"0p05").glob(f"*depth_{token}m.tif")
            tile = gdal.Open(str(path))
            band = tile.GetRasterBand(1)
            x, dx, _, y, _, dy = tile.GetGeoTransform()
            xx = np.rint((lon-x)/dx-.5).astype(int)
            yy = np.rint((lat-y)/dy-.5).astype(int)
            np.testing.assert_allclose(x+dx*(xx+.5), lon)
            np.testing.assert_allclose(y+dy*(yy+.5), lat)
            raw = band.ReadAsArray(xx.min().item(), yy.min().item(), lon.size, lat.size)
            raw = raw[np.ix_(yy-yy.min(), xx-xx.min())]
            data.append(np.where(raw == band.GetNoDataValue(), np.nan,
                                 raw/float(tile.GetMetadataItem("scale_factor"))))
        save(folder/f"{name}.nc", name, unit, np.stack(data), depths, lat, lon, "2010-07-01")


def member(root, model, frame, fine, coarse):
    work = root/model
    work.mkdir()
    depths, lat, lon = (np.sort(frame[c].unique()) for c in ("depth_m", "lat", "lon"))
    fields = frame.sort_values(["depth_m", "lat", "lon"])
    for role, date in (("historical", "2010-07-01"), ("future", "2095-07-01")):
        unit, = fields[role+"_unit"].unique()
        array = fields[role].to_numpy().reshape(len(depths), len(lat), len(lon))
        save(work/f"{role}.nc", "o2", unit, array, depths, lat, lon, date)
    products = downscale(root, model, fine, coarse, "remapbil")
    check_member(root, work, products, model)


def downscale(root, model, fine, coarse, delta_method):
    """Run the existing workers on paired climatologies staged under root."""
    work = root/model
    common = dict(BASELINE_TAG="2006-2014", FUTURE_TAG=WINDOW, OUT_PREFIX=model+"_o2")
    worker(CORE/"delta_from_climatologies.slurm.sh", work/"delta.log", **common,
           BASELINE_FILE=work/"historical.nc", FUTURE_FILE=work/"future.nc",
           OUT_DIR=work/"delta", REGRID_DELTA="yes", GRIDFILE=coarse, METHOD=delta_method,
           REGRID_OUT_DIR=work/"quarter", REGRID_SUFFIX="grid_0p25")
    delta, = (work/"quarter").glob("*.nc")
    products = root/"products/future"/model/"member"/SCENARIO/"o2"/WINDOW
    worker(CORE/"add_anomaly_to_baseline_with_coastal_fill.slurm.sh", work/"add.log", **common,
           BASELINE_FILE=root/"o2.nc", ANOMALY_FILE=delta, OUT_DIR=products/"0p05", TMP_DIR=work/"add_tmp",
           COASTAL_FILL="yes", COASTAL_MASK_FILE=root/"thetao.nc", COASTAL_MASK_VAR="thetao",
           COASTAL_FILL_REQUIRE_COMPLETE="yes", FILL_TOP_MISSING_ANOMALY="yes",
           REMAP_ANOMALY_TO_BASELINE="yes", ANOMALY_GRIDFILE=fine, ANOMALY_REGRID_METHOD="remapbil",
           WRITE_FILLED_ANOM="yes", FILLED_ANOM_DIR=work/"filled", NATIVE_SUFFIX="grid_0p05",
           REGRID_OUTPUT="yes", REGRID_GRIDFILE=coarse, REGRID_METHOD="remapdis",
           REGRID_OUT_DIR=products/"0p25", REGRID_SUFFIX="grid_0p25",
           OUTPUT_TIME_START="2090-01-01", OUTPUT_TIME_END="2100-12-31")
    return products


def check_member(root, work, products, model):
    filled, = (work/"filled").glob("*.nc")
    with xr.open_dataset(filled) as ds, xr.open_dataset(root/"o2.nc") as base:
        b = base.o2.values.astype(float)
        h = ds.o2_model_historical_filled.values * 1000
        d = ds.o2_filled.values * 1000
        assert np.array_equal(np.isnan(h), np.isnan(d))
        wet = np.isfinite(b)
        added = int((wet & ~np.isfinite(ds.o2.values) & np.isfinite(d)).sum())
        # Independent expression: cap the absolute loss at the same proportional loss.
        fraction = np.divide(b, h, out=np.ones_like(b), where=h > 0)
        expected = b + np.where(d < 0, d*np.minimum(1, fraction), d)
        selected = (d < 0) & (fraction < 1)
    for res, stride in (("0p05", 1), ("0p25", 5)):
        path, = (products/res).glob("*.nc")
        with xr.open_dataset(path) as ds:
            v, flags = ds.o2.values, ds[FLAG].values
            assert ds.o2.units == "mmol m-3" and ds.o2.oxygen_scale_factor == 1000
            assert ds.o2.oxygen_transfer_method == "limited_fractional_decline"
            assert np.nanmin(v) >= 0 and np.array_equal(np.isnan(v), np.isnan(flags))
            assert np.isin(flags[np.isfinite(flags)], [0, 1]).all()
            np.testing.assert_array_equal(np.isfinite(v), wet[..., ::stride, ::stride])
            print(model, res, "wet", np.isfinite(v).sum(), "fractional", int(np.nansum(flags)))
            if stride == 1:
                np.testing.assert_allclose(v, expected, atol=2e-5)
                np.testing.assert_array_equal(flags[wet], selected[wet])
                assert added > 0
                print("filled", added, "raw_negative", (b+d < 0).sum())
                native = path
            else:
                # Independently remap oxygen alone to check CDO's multi-field run.
                check = work/"check.nc"
                subprocess.run(["cdo", "-s", "-O", f"remapdis,{root/'grid_0.25.txt'}",
                                "-selname,o2", native, check], check=True)
                with xr.open_dataset(check) as reference:
                    target = np.where(wet[..., ::stride, ::stride], reference.o2.values, np.nan)
                    np.testing.assert_allclose(v, target, atol=2e-5)


def ensemble(root, resolution):
    worker(TOOLS/"build_ocean_downscaling_ensemble_products.sh", root/f"ens_{resolution}.log",
           PRODUCT_ROOT=root/"products", SCENARIO=SCENARIO, RESOLUTION=resolution,
           WINDOW=WINDOW, MIN_MODELS=5, VALIDATE_INPUT_TIME="fail")
    files = root/"products/future"
    inputs = []
    for model in MODELS:
        path, = (files/model/"member"/SCENARIO/"o2"/WINDOW/resolution).glob("*.nc")
        with xr.open_dataset(path) as ds:
            inputs.append(ds.o2.values.astype(float))
    stack = np.stack(inputs)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        expected = dict(mean=np.nanmean(stack, axis=0), sd=np.nanstd(stack, axis=0, ddof=1),
                        count=np.isfinite(stack).sum(axis=0))
    for stat, reference in expected.items():
        path, = (files/"ensemble"/("model_"+stat)/SCENARIO/"o2"/WINDOW/resolution).glob("*.nc")
        with xr.open_dataset(path) as ds:
            assert FLAG not in ds
            value = ds["model_count" if stat == "count" else "o2"].values
            np.testing.assert_allclose(value, reference, atol=2e-5)
    print(resolution, "ensemble mean, sample SD, valid count passed")


def export(root):
    """Use production exporters, then verify every decoded pixel against NetCDF."""
    from osgeo import gdal
    gdal.UseExceptions()

    (root/"tiles/layers").mkdir(parents=True)
    worker(TOOLS/"split_ocean_downscaling_products_by_depth.sh", root/"depths.log",
           IN_ROOT=root/"products", OUT_ROOT=root/"depths", SLURM_CPUS_PER_TASK=2)
    worker(TOOLS/"export_ocean_downscaling_products_to_geotiff.sh", root/"tiles.log",
           IN_ROOT=root/"depths", OUT_ROOT=root/"tiles/depths", GEOTIFF_PYTHON=sys.executable, NPROC=2)
    # Full catalogue manifest validation requires unrelated products including chl.
    worker(TOOLS/"create_cog_sample_products.sh", root/"cog.log",
           SOURCE_ROOT=root/"tiles", COG_ROOT=root/"cog", TMP_DIR=root/"tmp_cog",
           VALIDATE="no", WRITE_MANIFESTS="no", NPROC=2)
    files = list((root/"cog/depths").rglob("*.tif"))
    assert len(files) == (len(MODELS) + 3) * 4 * 2
    for path in files:
        src = root/"depths"/path.relative_to(root/"cog/depths").with_suffix(".nc")
        with xr.open_dataset(src) as ds:
            name = "model_count" if "model_count" in ds else "o2"
            expected = ds[name].values.squeeze()[::-1]
        tile = gdal.Open(str(path))
        assert tile.GetMetadataItem("LAYOUT", "IMAGE_STRUCTURE") == "COG"
        layer = tile.GetRasterBand(1)
        scale = float(tile.GetMetadataItem("scale_factor"))
        raw = layer.ReadAsArray()
        decoded = np.where(raw == layer.GetNoDataValue(), np.nan, raw/scale)
        np.testing.assert_allclose(decoded, expected, rtol=0, atol=.50001/scale)
    print(len(files), "verified COGs")


def history():
    """Exercise the time-series worker on two adjacent model rows off Ecuador."""
    root = Path(tempfile.mkdtemp(dir=ROOT/"cache", prefix="oxygen_contiguous_"))
    print(root)
    fine, coarse = (grid(root, step, -1, 1) for step in (.05, .25))
    with np.load(ROOT/"cache/oxygen_history/months.npz") as archive:
        data = dict(archive)
    np.testing.assert_equal(data["names"], ["hindcast", *MODELS])
    np.testing.assert_equal(data["lat"][11:13], [-1, 0])
    np.testing.assert_equal(data["lon"][:16], np.arange(-94, -78))
    coords = dict(time=[np.datetime64(f"{m//100}-{m%100:02d}-15", "s") for m in data["months"]],
                  lat=("lat", data["lat"][11:13].astype(float), dict(units="degrees_north")),
                  lon=("lon", data["lon"][:16].astype(float), dict(units="degrees_east")),
                  depth=("depth", data["depth"], dict(units="m", positive="down", axis="Z")))
    for i, name in enumerate(data["names"]):
        work = root/name
        work.mkdir()
        source = work/"source.nc"
        raw = data["oxygen"][i, :, :, 11:13, :16]
        ds = xr.Dataset({"o2": (DIMS, raw, dict(units=str(data["units"][i])))}, coords=coords)
        ds.to_netcdf(source, encoding={"o2": dict(_FillValue=-9999.)})
        for start in ([2006] if i == 0 else [2006, 2011]):
            worker(CORE/"climatology_window_from_timeseries.slurm.sh", work/f"{start}.log",
                   IN_FILE=source, WINDOW_START=f"{start}-01-01", WINDOW_END=f"{start+3}-12-31",
                   OUT_DIR=work, OUT_PREFIX="check")
        if i == 0:
            subprocess.run(["cdo", "-s", f"remapnn,{fine}", work/"check_clim_2006-2009.nc",
                            root/"o2.nc"], check=True)
            continue
        worker(CORE/"delta_from_climatologies.slurm.sh", work/"delta.log",
               BASELINE_FILE=work/"check_clim_2006-2009.nc", FUTURE_FILE=work/"check_clim_2011-2014.nc",
               OUT_DIR=work/"delta", REGRID_DELTA="yes", GRIDFILE=coarse, REGRID_OUT_DIR=work/"quarter")
        delta, = (work/"quarter").glob("*.nc")
        worker(CORE/"add_anomaly_to_baseline_with_coastal_fill.slurm.sh", work/"add.log",
               BASELINE_FILE=root/"o2.nc", ANOMALY_FILE=delta, OUT_DIR=work/"0p05",
               COASTAL_FILL_REQUIRE_COMPLETE="yes", FILL_TOP_MISSING_ANOMALY="yes",
               REMAP_ANOMALY_TO_BASELINE="yes", ANOMALY_GRIDFILE=fine,
               REGRID_OUTPUT="yes", REGRID_GRIDFILE=coarse, REGRID_OUT_DIR=work/"0p25",
               OUTPUT_TIME_START="2011-01-01", OUTPUT_TIME_END="2014-12-31")
        for res, stride in [("0p05", 1), ("0p25", 5)]:
            path, = (work/res).glob("*.nc")
            with xr.open_dataset(path) as ds, xr.open_dataset(root/"o2.nc") as b:
                assert ds.o2.min() >= 0
                valid = np.isfinite(b.o2.values[..., ::stride, ::stride])
                # The shallowest archived level is missing across the entire subset.
                assert not valid[:, 0].any()
                valid[:, 0] = valid[:, 1]
                np.testing.assert_equal(np.isfinite(ds.o2.values), valid)
                for field in ("o2", FLAG):
                    np.testing.assert_equal(ds[field].values[:, 0], ds[field].values[:, 1])
                print(name, res, ds.o2.shape, int(ds.o2.count()), int(ds[FLAG].sum()))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--export", action="store_true", help="also check raster exports (Bash 5)")
    parser.add_argument("--history-only", action="store_true", help="run the monthly Ecuador check")
    args = parser.parse_args()
    if args.history_only:
        return history()
    frame = pd.read_csv(ROOT/"cache/oxygen_pilot/samples.csv")
    frame = frame[(frame.slice == "annual") & frame.lat.isin([-15, -10, -5])]
    root = Path(tempfile.mkdtemp(dir=ROOT/"cache", prefix="oxygen_subset_"))
    print(root)
    fine, coarse = grid(root, .05), grid(root, .25)
    baseline(root, np.sort(frame.depth_m.unique()), fine)
    for model in MODELS:
        member(root, model, frame[frame.model == model], fine, coarse)
    for resolution in ("0p05", "0p25"):
        ensemble(root, resolution)
    if args.export:
        export(root)


if __name__ == "__main__":
    main()
