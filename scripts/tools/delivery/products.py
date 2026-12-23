#!/usr/bin/env python3
# ==============================================================================
#  Select and verify ocean delivery products
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Organize model products and validate native depth and layer exports
#
#  See docs/ocean_delivery.md for usage and recovery.
# ==============================================================================

"""Reuse the project writers and check derivatives against their NetCDF source."""

from pathlib import Path
import sys

import netCDF4 as nc
import numpy as np

HERE = Path(__file__).resolve().parent
OPS = HERE.parent / "oxygen_pilot/operations"
sys.path.insert(0, str(OPS))

import common as c  # noqa: E402
import exports  # noqa: E402
import time_audit  # noqa: E402
from common import b, p, require  # noqa: E402

RAW = "ocean_downscaling_products"
VIEW = "ocean_downscaling_sample_products_geotiff"
COG = "ocean_downscaling_sample_products_cog"
EDGES = (0, 25, 50, 100, 200, 400, 600, 800, 1000, 1500, 2000, 3000, 4000, 5000, 6000)
SURFACE = {"mlotst", "siconc", "zos"}


def product(relative, downscaled=False):
    """Recognize one period and move the window ahead of resolution for delivery."""
    parts = relative.parts
    require(
        not relative.is_absolute() and ".." not in parts and relative.suffix == ".nc",
        f"Invalid relative product {relative}",
    )
    if downscaled:
        model, member, scenario, variable, grid, window, *tail = parts
        parts = ("future", model, member, scenario, variable, window, grid, *tail)
    if parts[0] == "baseline":
        _, variable, grid, *tail = parts
        window, scenario, member, model = p.HIST, "baseline", "baseline", "baseline"
    else:
        kind, model, member, scenario, variable, window, grid, *tail = parts
        require(
            kind == "future"
            and model in (*b.MODELS, "ensemble")
            and scenario in b.SCENARIOS
            and window in b.WINDOWS,
            f"Unknown scope {relative}",
        )
        require(
            member in b.STATS if model == "ensemble" else member == c.member(model),
            f"Unexpected member {relative}",
        )
    require(grid in b.GRIDS and variable in c.VARIABLES, f"Unknown variable or grid {relative}")
    token = time_audit.label(relative)
    require(
        window in relative.name and tail[:-1] == ([p.mode(token)] if token else []),
        f"Wrong window or period directory {relative}",
    )
    field = "model_count" if member == "model_count" else variable
    families = ["depths"] if field == "model_count" else ["depths", "layers"]
    return dict(
        relative=str(Path(*parts)),
        field=field,
        variable=variable,
        grid=grid,
        scenario=scenario,
        window=window,
        period=token,
        families=families,
        viewer=grid == "0p05" and not token and field != "model_count",
    )


def identity(item):
    """One scientific position even if the producer changes the basename."""
    return str(Path(item["relative"]).parent / (item["period"] or "whole"))


def trial_directory():
    """Find the original comparison tables locally or in a verified operations kit."""
    expected = {
        "0p05": "17483dfb0f90ee09035f1cc54fc736f1838547869cd1962b581a8b0e37ab3485",
        "0p25": "9cf0274ea2d8686064c9bb85e870cf436b76973dec414be6ae651b6f2c5a7985",
    }
    for folder in (
        c.HERE / "trial",
        c.ROOT.parents[2] / "cache/oxygen-grit-1365755",
        Path.home() / c.KIT_NAME / "operations/trial",
        Path.home() / ("oxygen-rebuild-" + c.PIN[:12]) / "operations/trial",
    ):
        if folder.is_dir():
            for grid, expected_sha in expected.items():
                require(
                    p.sha(folder / f"coverage-{grid}.csv") == expected_sha, "Trial coverage changed"
                )
            return folder
    raise FileNotFoundError("Missing comparison tables for oxygen group 8")


def published(indices):
    """Use only fully published, explicitly listed oxygen exports."""
    for i in c.indices(indices):
        report = c.receipt(i)
        c.check_coverage(report, trial_directory() if i == 8 else None)
        sources = exports.sources(i)
        require(
            len(sources) == 16
            and sorted(map(str, sources.values())) == sorted(report["pending_exports"]),
            "Incomplete oxygen export list",
        )
        for key, source in sources.items():
            item = dict(
                product(source.relative_to(p.SB5 / RAW)),
                source=str(source),
                expected=report["outputs"][key],
                group=i,
            )
            if item["field"] == "model_count":
                wet_key = item["grid"] + "/wet"
                wet = b.targets(p.SB5, b.GROUPS[i])[wet_key]
                item["mask"] = str(wet.relative_to(p.SB5))
                item["mask_sha256"] = report["outputs"][wet_key]
            yield item


def thickness(ds, levels):
    axis = ds["depth"]
    for name in (
        getattr(axis, "bounds", ""),
        "depth_bnds",
        "depth_bounds",
        "lev_bnds",
        "lev_bounds",
    ):
        if name and name in ds.variables:
            var = ds[name]
            edges = b.array(var, ...)
            require(var.ndim == 2 and "depth" in var.dimensions, "Bad depth bounds")
            if var.dimensions[0] != "depth":
                edges = edges.T
            require(edges.shape == (len(levels), 2), "Misaligned depth bounds")
            weights = edges[:, 1] - edges[:, 0]
            break
    else:
        if len(levels) == 1:
            return np.ones(1)
        mid = (levels[:-1] + levels[1:]) / 2
        weights = np.diff(np.r_[max(0, 2 * levels[0] - mid[0]), mid, 2 * levels[-1] - mid[-1]])
    require(np.isfinite(weights).all() and (weights > 0).all(), "Invalid layer thickness")
    return weights


def expected(ds, item, family):
    """Mirror the existing centre selection. Never average contributor counts."""
    name = Path(item["relative"]).stem
    field = ds[item["field"]]
    if "depth" not in field.dimensions:
        require(
            item["variable"] in SURFACE
            and field.dimensions in (("lat", "lon"), ("time", "lat", "lon")),
            "Unexpected surface variable",
        )
        yield name + ".nc", None, None
        return
    require(
        field.dimensions == p.DIMS and ds["depth"].units in ("m", "meter", "meters", "metres"),
        "Expected time, depth in metres, lat, lon",
    )
    z = b.array(ds["depth"], ...)
    require(np.isfinite(z).all() and (z >= 0).all() and (np.diff(z) > 0).all(), "Invalid depths")
    if family == "depths":
        for i in np.flatnonzero(z <= 600):
            token = f"{z[i]:08.3f}".replace(".", "p")
            yield f"{name}_depth_{token}m.nc", [(i, 1.0)], float(z[i])
    else:
        require(item["field"] != "model_count", "Layer counts have no defined interpretation")
        weights = thickness(ds, z)
        for low, high in zip(EDGES, EDGES[1:]):
            ix = np.flatnonzero((z >= low) & (z < high))
            if len(ix):
                yield (
                    f"{name}_layer_{low:04d}_{high:04d}m.nc",
                    list(zip(ix, weights[ix])),
                    (low, high),
                )


def check_values(source, target, name, indices):
    """Recompute thickness-weighted means in bounded latitude bands."""
    raw, out = source[name], target[name]
    require(getattr(raw, "units", None) == getattr(out, "units", None), "Units changed")
    require(out.dimensions == tuple(d for d in raw.dimensions if d != "depth"), "Axes changed")
    for start in range(0, len(source["lat"]), 128):
        rows = slice(start, start + 128)
        values = b.array(out, (..., rows, slice(None))).reshape(-1, len(source["lon"]))
        require(not np.isinf(values).any(), "Infinite derived value")
        if indices is None:
            reference = b.array(raw, (..., rows, slice(None))).reshape(values.shape)
        elif len(indices) == 1:
            reference = b.array(raw, (0, indices[0][0], rows, slice(None)))
        else:
            total = np.zeros_like(values)
            weight = np.zeros_like(values)
            for k, dz in indices:
                layer = b.array(raw, (0, k, rows, slice(None)))
                valid = np.isfinite(layer)
                total[valid] += layer[valid] * dz
                weight[valid] += dz
            reference = np.divide(total, weight, out=np.full_like(total, np.nan), where=weight > 0)
        np.testing.assert_allclose(values, reference, rtol=1e-6, atol=1e-12, equal_nan=True)


def dates(ds):
    """Compare decoded dates even when xarray chooses different reference units."""
    t = ds["time"]
    name = getattr(t, "climatology", None) or getattr(t, "bounds", None)
    require(
        t.shape == (1,) and name in ds.variables and ds[name].shape == (1, 2), "Invalid time bounds"
    )
    calendar = getattr(t, "calendar", "standard")

    def decoded(v):
        values = v[:].ravel()
        require(not np.ma.is_masked(values), "Missing time")
        return [
            str(x)
            for x in nc.num2date(
                values, getattr(v, "units", t.units), getattr(v, "calendar", calendar)
            )
        ]

    metadata = {
        key: str(getattr(ds, key)) for key in ds.ncattrs() if key.startswith("climatology_")
    }
    return calendar, name, decoded(t), decoded(ds[name]), metadata


def validate(raw, tree, item, family):
    """Check every expected file, coordinate, time interval, value and mask."""
    rel = Path(item["relative"])
    root = tree / (RAW + "_" + family)
    with nc.Dataset(raw) as src:
        items = list(expected(src, item, family))
        paths = {rel.parent / name for name, _, _ in items}
        require(
            items
            and len(items) == len(paths)
            and paths == {f.relative_to(root) for f in root.rglob("*.nc")},
            f"Missing, extra or ambiguous {family} products for {rel}",
        )
        for name, indices, label in items:
            with nc.Dataset(root / rel.parent / name) as dst:
                for axis in ("lon", "lat"):
                    np.testing.assert_array_equal(src[axis][:], dst[axis][:])
                require(dates(src) == dates(dst), "Time interval changed")
                if isinstance(label, tuple):
                    require(
                        (dst.depth_bin_lower_m, dst.depth_bin_upper_m) == label, "Wrong depth bin"
                    )
                elif label is not None:
                    require(float(dst["depth"][...]) == label, "Wrong depth")
                check_values(src, dst, item["field"], indices)
    return sorted(paths)


def verify_mask(counts, mask):
    """Keep a zero count on wet cells distinguishable from dry cells."""
    require(
        mask["wet"].dimensions == p.DIMS[1:] and counts["model_count"].dimensions == p.DIMS,
        "Unexpected count or mask dimensions",
    )
    for axis in p.DIMS[1:]:
        np.testing.assert_array_equal(mask[axis][:], counts[axis][:])
    for level in range(len(mask["depth"])):
        wet = b.array(mask["wet"], level)
        n = b.array(counts["model_count"], (0, level))
        require(
            np.isin(wet, [0, 1]).all()
            and np.isin(n, range(len(b.MODELS) + 1)).all()
            and (n[wet == 0] == 0).all(),
            "Invalid count or dry-cell contribution",
        )


def build(tree, logs, item):
    """Generate all formats for one isolated, hash-checked source."""
    field = item["field"]
    raw = tree / RAW / item["relative"]
    with nc.Dataset(raw) as ds:
        require(field in ds.variables, f"Missing {field}")
        require(ds[field].shape[-2:] == (len(ds["lat"]), len(ds["lon"])), "Wrong field grid")
        for axis in ("lat", "lon"):
            step = np.abs(np.diff(b.array(ds[axis], ...)))
            require(
                len(step) > 0
                and np.allclose(step, float(item["grid"].replace("p", ".")), rtol=0, atol=2e-5),
                f"Wrong grid spacing for {axis}",
            )
        if item["scenario"] != "baseline" or item["period"]:
            time_audit.check_time(ds, item["window"], item["period"])
        dates(ds)
        if "mask" in item:
            with nc.Dataset(tree / item["mask"]) as mask:
                verify_mask(ds, mask)
    counts = {}
    for family in item["families"]:
        work = logs / family
        work.mkdir(parents=True)
        root = tree / (RAW + "_" + family)
        tif = tree / (root.name + "_geotiff")
        parquet = tree / (root.name + "_parquet")
        if family == "depths":
            exports.worker(work, "split", IN_ROOT=tree / RAW, OUT_ROOT=root, MAX_DEPTH_M="600")
        else:
            exports.worker(work, "aggregate", IN_ROOT=tree / RAW, OUT_ROOT=root, BIN_SET="fine")
        paths = validate(raw, tree, item, family)
        exports.worker(work, "tif", IN_ROOT=root, OUT_ROOT=tif)
        exports.worker(work, "parquet", IN_ROOT=root, OUT_ROOT=parquet)
        counts[family] = len(paths)
        for path in paths:
            raster = path.with_suffix(".tif")
            with nc.Dataset(root / path) as ds:
                x, y = ds["lon"][:], ds["lat"][:]
                values = b.array(ds[field], ...).reshape(len(y), len(x))
                exports.table_check(parquet / path.with_suffix(".parquet"), values, field, x, y)
                exports.decode(tif / raster, values, field, x, y)
    if item["viewer"]:
        # Each worker sees a single source. Check every resulting COG against
        # its own NetCDF instead of applying the full Shiny catalogue row totals.
        viewer = tree / VIEW
        exports.worker(
            logs,
            "viewer",
            STAGE_ROOT=viewer,
            PRODUCT_FAMILIES="layers depths",
            DRY_RUN="no",
            LAYERS_SOURCE_ROOT=tree / (RAW + "_layers_geotiff"),
            DEPTHS_SOURCE_ROOT=tree / (RAW + "_depths_geotiff"),
        )
        exports.worker(
            logs,
            "cog",
            SOURCE_ROOT=viewer,
            COG_ROOT=tree / COG,
            VALIDATE="no",
            WRITE_MANIFESTS="yes",
            EXPECT_LAYERS_ROWS=counts["layers"],
            EXPECT_DEPTHS_ROWS=counts["depths"],
            EXPECT_COMBINED_ROWS=sum(counts.values()),
        )
        for family in item["families"]:
            root = tree / (RAW + "_" + family)
            for path in root.rglob("*.nc"):
                raster = path.relative_to(root).with_suffix(".tif")
                require(
                    p.sha(viewer / family / raster)
                    == p.sha(tree / (root.name + "_geotiff") / raster),
                    "Viewer copy mismatch",
                )
                with nc.Dataset(path) as ds:
                    x, y = ds["lon"][:], ds["lat"][:]
                    values = b.array(ds[field], ...).reshape(len(y), len(x))
                    exports.decode(
                        tree / COG / family / path.relative_to(root).with_suffix(".tif"),
                        values,
                        field,
                        x,
                        y,
                        True,
                    )
