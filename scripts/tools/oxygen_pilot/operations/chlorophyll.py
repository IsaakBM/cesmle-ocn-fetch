#!/usr/bin/env python3
# ==============================================================================
#  Audit UKESM chlorophyll units, rejected cells and downstream products
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Recompute the native log change from the paired climatologies
#    - Compare each downscaled UKESM member with its curated copy
#    - Check five-model statistics and decoded depth exports on both grids
#
#  Usage
#    python3 operations/chlorophyll.py 8 <new_report_directory>
#    Use 0-8 for all whole windows. Use --exports for depth and raster checks.
# ==============================================================================

"""Read-only chlorophyll checks. Keep unavailable files distinct from numerical failures."""

import argparse
from contextlib import ExitStack
from pathlib import Path
import os

import netCDF4 as nc
import numpy as np

from common import b, p, UK, require, indices, variable_path, write_json, private_out

# ==============================================================================
# Log-ratio controls from run_delta_from_climatologies.sh
# ==============================================================================

FLAG = "chl_log_ratio_qc_valid"
FLOOR = 1e-12
FACTORS = {"kgm-3": 1e6, "mgm-3": 1.0, "gm-3": 1000.0, "ugm-3": 0.001}


def units(var):
    name = (
        var.units.lower().replace(" ", "").replace("/m3", "m-3").replace("^", "").replace("µ", "u")
    )
    require(name in FACTORS, "Unknown chlorophyll units " + var.units)
    return FACTORS[name]


def delta_check(h, f, d, q):
    """A constant unit conversion cancels in the ratio. Apply the floor in source units."""
    paired = np.isfinite(h) & np.isfinite(f)
    valid = paired & (h >= FLOOR) & (f >= FLOOR)
    ratio = np.divide(f, h, out=np.ones_like(h, dtype=float), where=valid)
    rejected = valid & ((ratio < 0.01) | (ratio > 100))
    expected = np.where(paired & ~rejected, np.log(ratio), np.nan)
    np.testing.assert_allclose(d, expected, rtol=2e-6, atol=1e-6)
    np.testing.assert_array_equal(q, ~rejected)
    return int(rejected.sum()), int((paired & ~valid).sum())


def compatible(a, bds):
    for axis in ("lat", "lon", "depth"):
        np.testing.assert_allclose(a[axis][:], bds[axis][:], rtol=0, atol=1e-6)


def native(root, group, paths):
    source = p.inputs((UK, *group), root)
    with (
        nc.Dataset(variable_path(source["historical"], "chl")) as h,
        nc.Dataset(variable_path(source["future"], "chl")) as f,
        nc.Dataset(paths[UK + "/native"]) as d,
        nc.Dataset(variable_path(source["base"], "chl")) as baseline,
    ):
        scale = units(h["chl"])
        require(
            scale == units(f["chl"]) and units(baseline["chl"]) == 1,
            "Historical/future or baseline unit mismatch",
        )
        compatible(h, f)
        compatible(h, d)
        var = d["chl"]
        require(
            var.units == "1"
            and var.delta_mode == "log_ratio"
            and var.invalid_log_ratio_policy == "no_change"
            and np.isclose(var.log_ratio_floor, FLOOR, rtol=1e-7, atol=0)
            and np.allclose([var.log_ratio_min_factor, var.log_ratio_max_factor], [0.01, 100]),
            "Unexpected log-ratio configuration",
        )
        rows = []
        for k, z in enumerate(h["depth"][:]):
            x, y, change, q = [b.array(v, (0, k)) for v in (h["chl"], f["chl"], var, d[FLAG])]
            rejected, unchanged = delta_check(x, y, change, q)
            rows.append(
                dict(
                    depth=float(z),
                    rejected=rejected,
                    no_change=unchanged,
                    historical_max_mg=float(np.nanmax(x)) * scale if np.isfinite(x).any() else None,
                    future_max_mg=float(np.nanmax(y)) * scale if np.isfinite(y).any() else None,
                )
            )
        return dict(units=h["chl"].units, to_mg_m3=scale, levels=rows)


# ==============================================================================
# Compare native-resolution slices and the packed viewer raster
# ==============================================================================


def compare_raster(path, values, lat, lon):
    from osgeo import gdal

    gdal.UseExceptions()
    ds = gdal.Open(str(path))
    band = ds.GetRasterBand(1)
    scale = float(ds.GetMetadataItem("scale_factor"))
    require(
        scale == 10000 and ds.GetMetadataItem("units") in ("mg m-3", "mg/m3"),
        "Unexpected raster encoding",
    )
    x, dx, rx, y, ry, dy = ds.GetGeoTransform()
    require(rx == ry == 0 and dy < 0 and dx > 0, "Unexpected raster orientation")
    np.testing.assert_allclose(x + dx * (np.arange(ds.RasterXSize) + 0.5), lon, atol=1e-5, rtol=0)
    np.testing.assert_allclose(
        y + dy * (np.arange(ds.RasterYSize) + 0.5), np.sort(lat)[::-1], atol=1e-5, rtol=0
    )
    raw = band.ReadAsArray()
    decoded = np.where(raw == band.GetNoDataValue(), np.nan, raw.astype(float) / scale)
    np.testing.assert_allclose(
        decoded, values[::-1] if lat[0] < lat[-1] else values, rtol=0, atol=0.51 / scale
    )


def depth_exports(root, path, ds, values, z, grid):
    rel = path.relative_to(root / "ocean_downscaling_products")
    suffix = rel.stem + f"_depth_{z:08.3f}m".replace(".", "p")
    base = rel.parent / suffix
    checks = []
    for family in ("bydepth", "depths"):
        if family == "depths" and z > 600:
            continue
        directory = "ocean_downscaling_products_" + family
        for item in (
            root / directory / base.with_suffix(".nc"),
            root / (directory + "_geotiff") / base.with_suffix(".tif"),
        ):
            if not item.is_file():
                continue
            if item.suffix == ".nc":
                with nc.Dataset(item) as data:
                    key = "model_count" if "model_count" in rel.parts else "chl"
                    np.testing.assert_array_equal(b.array(data[key], ...).squeeze(), values)
            elif "model_count" not in rel.parts:
                compare_raster(item, values, ds["lat"][:], ds["lon"][:])
            else:
                continue
            checks.append(str(item))
    if z <= 600 and grid == "0p05" and "model_count" not in rel.parts:
        for kind in ("geotiff", "cog"):
            item = (
                root
                / ("ocean_downscaling_sample_products_" + kind)
                / "depths"
                / base.with_suffix(".tif")
            )
            if item.is_file():
                compare_raster(item, values, ds["lat"][:], ds["lon"][:])
                checks.append(str(item))
        if not checks:
            raise FileNotFoundError("No matching depth exports: " + str(base))
    return checks


# ==============================================================================
# Check every model contribution, mask and summary statistic
# ==============================================================================


def check_grid(root, group, paths, grid, exports):
    with ExitStack() as stack:

        def read(key):
            return stack.enter_context(nc.Dataset(paths[key]))

        models = [read(m + "/" + grid) for m in b.MODELS]
        uk = models[b.MODELS.index(UK)]
        original = read(UK + "/" + b.GRIDS[grid][0])
        stats = [read(grid + "/" + key) for key in b.STATS]
        for ds in [*models, original, *stats]:
            compatible(uk, ds)
            if ds is not stats[0]:
                require(units(ds["chl"]) == 1, "Expected mg/m3")
        for ds in stats:
            labels = getattr(ds, "ensemble_members", "") or getattr(ds, "history", "")
            require(all(m in labels for m in b.MODELS), "Missing five-model provenance")
        require(uk["chl"].anomaly_mode == "log_ratio", "Unexpected downscaling rule")
        rows = []
        for k, z in enumerate(uk["depth"][:]):
            ix = (0, k)
            members = np.stack([b.array(ds["chl"], ix) for ds in models])
            q = b.array(uk[FLAG], ix)
            value = members[b.MODELS.index(UK)]
            np.testing.assert_array_equal(value, b.array(original["chl"], ix))
            np.testing.assert_array_equal(q, b.array(original[FLAG], ix))
            require(
                np.isin(q[np.isfinite(q)], [0, 1]).all()
                and np.all(q[np.isfinite(value)] == 1)
                and not (value < 0).any(),
                "Invalid UKESM contribution",
            )
            fields = [
                b.array(ds["model_count" if j == 0 else "chl"], ix) for j, ds in enumerate(stats)
            ]
            b.check_stats(members, *fields, np.ones_like(value, dtype=bool))
            checked = []
            if exports:
                for key, data in zip((UK, *b.STATS), (value, *fields)):
                    path = paths[UK + "/" + grid if key == UK else grid + "/" + key]
                    checked.extend(depth_exports(root, path, uk, data, float(z), grid))
            rows.append(
                dict(
                    depth=float(z),
                    qc_zero=int((q == 0).sum()),
                    valid=int(np.isfinite(value).sum()),
                    checked_exports=checked,
                )
            )
        require(sum(row["valid"] for row in rows) > 0, "Empty UKESM product")
        return rows


def run(root, selected, out, exports):
    """Keep independent results for the model delta and each grid."""
    os.environ["GDAL_PAM_ENABLED"] = "NO"
    ok = True
    for i in selected:
        group = b.GROUPS[i]
        paths = {k: variable_path(v, "chl") for k, v in b.targets(root, group).items()}
        for stage in ("native", *b.GRIDS):
            try:
                values = (
                    native(root, group, paths)
                    if stage == "native"
                    else check_grid(root, group, paths, stage, exports)
                )
                record = dict(status="PASS", values=values)
            except (OSError, RuntimeError) as exc:
                record = dict(status="UNKNOWN", reason=str(exc))
            except (ValueError, KeyError, AssertionError, AttributeError, IndexError) as exc:
                record = dict(status="REVIEW", reason=str(exc)[:800])
            write_json(
                out / f"chl-{i:03d}-{stage}.json",
                dict(group=group, exports_requested=exports, **record),
            )
            print(i, stage, record["status"], record.get("reason", ""), flush=True)
            ok &= record["status"] == "PASS"
    return ok


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("groups")
    parser.add_argument("out", type=Path)
    parser.add_argument("--exports", action="store_true")
    args = parser.parse_args()
    if not run(p.SB5, indices(args.groups), private_out(args.out), args.exports):
        raise SystemExit(2)
