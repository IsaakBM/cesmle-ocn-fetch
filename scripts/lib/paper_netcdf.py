# ==============================================================================
#  Organise a private copy of reviewed NetCDF fields and extract native slices
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. This is an offline verification step only.
#
#  Imported only for scripts/ocean_pipeline.py netcdf. For the exact arguments,
#  see docs/phase5_delivery.md. Read a pinned selection, originals and masks.
#  Create one private attempt with full copies, slices and a review record.
#  No submission, replacement, automatic cleanup or publication.
# ==============================================================================

"""Keep the source encoding and verify selected planes in bounded strips."""

from contextlib import ExitStack
from datetime import datetime, timedelta
import calendar
import json
import os
from pathlib import Path
import re
import shutil

import netCDF4 as nc
import numpy as np

from paper_delivery import build, reconcile
from paper_selection import require
from paper_workflow import SEASONS


# ==============================================================================
#  1. Check the decoded time interval, physical axes and product identity
# ==============================================================================

ORIGINAL = "ocean_downscaling_products"
DEPTHS = ORIGINAL + "_depths"
HORIZONTAL = ("lat", "lon")
CALENDARS = ("standard", "gregorian", "proleptic_gregorian")


def finite(variable):
    data = variable[...]
    require(not np.ma.is_masked(data) and np.isfinite(data).all(), f"Invalid {variable.name}")
    return np.asarray(data)


def interval(item):
    first, last = map(int, item["window"].split("-"))
    period = item["period"]
    start, end = 1, 12
    if period.isdigit():
        start = end = int(period)
    elif period in SEASONS:
        start, _, end = SEASONS[period]
        if period == "DJF":
            first -= 1
            start = 12
    return datetime(first, start, 1), datetime(last, end, calendar.monthrange(last, end)[1])


def check_time(ds, item):
    time = ds["time"]
    links = [time.getncattr(k) for k in ("climatology", "bounds") if k in time.ncattrs()]
    require(time.dimensions == ("time",) and time.shape == (1,) and len(links) == 1
            and links[0] in ds.variables, "Missing or ambiguous time bounds")
    bounds = ds[links[0]]
    require(bounds.dimensions == ("time", "bnds") and bounds.shape == (1, 2)
            and getattr(time, "calendar", None) in CALENDARS and hasattr(time, "units"),
            "Unsupported calendar or bounds")
    require(getattr(bounds, "calendar", time.calendar) == time.calendar,
            "Conflicting calendars")
    start, end = interval(item)
    midpoint = start + timedelta(days=(end - start).days // 2)
    for variable, expected in ((time, [midpoint]), (bounds, [start, end])):
        dates = nc.num2date(finite(variable).ravel(), getattr(variable, "units", time.units),
                            time.calendar, only_use_cftime_datetimes=False,
                            only_use_python_datetimes=True)
        require(list(dates) == expected, "Wrong decoded interval or midpoint")

    period = item["period"]
    years = int(item["window"][-4:]) - int(item["window"][:4]) + 1
    metadata = {"climatology_window_start": start.date().isoformat(),
                "climatology_window_end": end.date().isoformat()}
    if period == "whole":
        require(not {"climatology_month", "climatology_season"}.intersection(ds.ncattrs()),
                "Subannual labels on whole-period field")
        require(getattr(ds, "climatology_product_type", "whole") == "whole", "Wrong period label")
        if "climatology_selected_timesteps" in ds.ncattrs():
            metadata.update(climatology_selected_timesteps=12 * years)
    elif period.isdigit():
        require("climatology_season" not in ds.ncattrs(), "Mixed period labels")
        metadata.update(climatology_product_type="monthly", climatology_month=int(period),
                        climatology_selected_timesteps=years)
    else:
        require("climatology_month" not in ds.ncattrs() and getattr(ds, "climatology_weighting", ""),
                "Mixed seasonal labels or missing weighting")
        metadata.update(climatology_product_type="seasonal", climatology_season=period,
                        climatology_selected_timesteps=3 * years, climatology_season_years=years)
    for key, value in metadata.items():
        require(str(getattr(ds, key, "")) == str(value), f"Invalid {key}")
    return links[0]


def check_axes(ds, item):
    for name, units, low, high in (("lat", "degrees_north", -90, 90),
                                    ("lon", "degrees_east", -180, 360)):
        axis = ds[name]
        require(axis.dimensions == (name,) and getattr(axis, "units", None) == units,
                f"Unexpected {name} metadata")
        values = finite(axis).astype(np.float64)
        step = np.diff(values)
        # Match the pilot's 0.00002 degree allowance for float32 coordinate
        # spacing only. Readback must preserve the actual coordinates exactly.
        require(len(step) and (np.all(step > 0) or np.all(step < 0))
                and values.min() >= low and values.max() <= high
                and (name != "lon" or np.ptp(values) < 360)
                and np.allclose(abs(step), float(item["grid"].replace("p", ".")), atol=2e-5, rtol=0),
                f"Invalid {name} grid")
    if item["role"] == "full_depth":
        axis = ds["depth"]
        require(axis.dimensions == ("depth",) and getattr(axis, "positive", None) == "down"
                and getattr(axis, "units", None) in ("m", "metres", "meters", "meter")
                and np.array_equal(finite(axis), item["native_depths_m"]), "Unverified native depths")


def check_source(ds, item):
    field = "model_count" if item["member"] == "model_count" else item["variable"]
    dims = ("time",) + (("depth",) if item["role"] == "full_depth" else ()) + HORIZONTAL
    require(not ds.groups and set(ds.dimensions) == set(dims) | {"bnds"}
            and field in ds.variables and ds[field].dimensions == dims
            and getattr(ds[field], "units", None) == item["units"], "Wrong field, dimensions or units")
    require(set(dims) <= set(ds.variables), "Missing coordinates")
    for obj in (ds, *ds.variables.values()):
        require(not any(k.lower().startswith(("depth_bin", "pelagic", "layer_bin"))
                        for k in obj.ncattrs()), "Retired vertical product")
    require(not re.search(r"\bdepth\s*:", getattr(ds[field], "cell_methods", ""), re.I),
            "Aggregated depth field")
    if item["model"] == "ensemble":
        for key, column in (("product_statistic", "member"), ("ensemble_variable", "variable"),
                            ("ensemble_scenario", "scenario"), ("ensemble_window", "window"),
                            ("ensemble_resolution", "grid")):
            require(getattr(ds, key, item[column]) == item[column], f"Conflicting {key}")
    for key, value in (("source_id", item["model"]), ("variant_label", item["member"]),
                       ("experiment_id", item["scenario"])):
        if item["model"] not in ("baseline", "ensemble"):
            require(getattr(ds, key, value) == value, f"Conflicting {key}")
    allowed = set(dims) | {"bnds", field, check_time(ds, item)}
    for axis in set(dims) - {"time"}:
        if hasattr(ds[axis], "bounds"):
            name = ds[axis].bounds
            require(name in ds.variables and ds[name].dimensions == (axis, "bnds"),
                    "Misaligned coordinate bounds")
            finite(ds[name])
            allowed.add(name)
    require("bnds" not in ds.variables or ds["bnds"].dimensions == ("bnds",), "Wrong bounds index")
    require(set(ds.variables) <= allowed and all(getattr(v.dtype, "kind", "") in ("i", "u", "f")
                                                for v in ds.variables.values()),
            "Unreviewed variables or data type")
    require(set(getattr(ds[field], "coordinates", "").split()) <= set(dims),
            "Unexpected auxiliary coordinate")
    check_axes(ds, item)
    return field


# ==============================================================================
#  2. Retain raw packed values and compare the decoded masks and values
# ==============================================================================

def sections(variable, level):
    """Use the same bounded row range on both sides of a depth selection."""
    dims = variable.dimensions
    rows = variable.shape[dims.index("lat")] if "lat" in dims else 1
    for first in range(0, rows, 128):
        source = tuple(level if d == "depth" else slice(first, first + 128) if d == "lat"
                       else slice(None) for d in dims)
        target = tuple(s for d, s in zip(dims, source) if d != "depth")
        yield source, target


def attributes(variable, field):
    attrs = {key: variable.getncattr(key) for key in variable.ncattrs()}
    if variable.name == field:
        coords = attrs.get("coordinates", "").split()
        if "depth" not in coords:
            attrs["coordinates"] = " ".join(coords + ["depth"])
    return attrs


def write_level(src, path, field, level):
    """Select one native index. Keep depth as a scalar coordinate, never a bin."""
    with nc.Dataset(path, "w", clobber=False, format="NETCDF4") as dst:
        dst.setncatts({k: src.getncattr(k) for k in src.ncattrs()})
        for name, dim in src.dimensions.items():
            if name != "depth":
                dst.createDimension(name, len(dim))
        for name, var in src.variables.items():
            attrs = attributes(var, field)
            dims = tuple(d for d in var.dimensions if d != "depth")
            out = dst.createVariable(name, var.dtype, dims, fill_value=attrs.pop("_FillValue", None),
                                     zlib=name == field, complevel=2)
            out.setncatts(attrs)
            out.set_auto_maskandscale(False)
            var.set_auto_maskandscale(False)
            try:
                for before, after in sections(var, level):
                    out[after] = var[before]
            finally:
                var.set_auto_maskandscale(True)


def same_attributes(expected, obj):
    require(set(expected) == set(obj.ncattrs()), "Changed attribute set")
    for key, value in expected.items():
        actual = obj.getncattr(key)
        numeric = np.asarray(value).dtype.kind in "iuf"
        require(np.array_equal(value, actual, equal_nan=numeric), f"Changed attribute {key}")


def check_level(src, path, field, level):
    with nc.Dataset(path) as dst:
        require(set(src.variables) == set(dst.variables) and set(dst.dimensions) == set(src.dimensions) - {"depth"},
                "Changed variable or dimension set")
        same_attributes({k: src.getncattr(k) for k in src.ncattrs()}, dst)
        for name, var in src.variables.items():
            out = dst[name]
            require(out.dimensions == tuple(d for d in var.dimensions if d != "depth")
                    and out.dtype == var.dtype, "Changed slice encoding")
            same_attributes(attributes(var, field), out)
            for before, after in sections(var, level):
                left, right = np.ma.asarray(var[before]), np.ma.asarray(out[after])
                require(np.array_equal(np.ma.getmaskarray(left), np.ma.getmaskarray(right))
                        and np.array_equal(left.compressed(), right.compressed()),
                        f"Changed mask or value in {name}")


def check_values(src, field, wet, contributors):
    """Inspect even the deeper source levels that remain only in the original."""
    var = src[field]
    if field == "model_count":
        limit = getattr(src, "n_ensemble_members", getattr(var, "valid_max", contributors))
        require(limit in range(1, contributors + 1) and getattr(var, "valid_max", limit) == limit,
                "Inconsistent ensemble support")
        contributors = int(limit)
    if wet is not None:
        require("wet" in wet.variables and wet["wet"].dimensions == var.dimensions[1:],
                "Wrong wet mask dimensions")
        for name in var.dimensions[1:]:
            require(name in wet.variables and wet[name].dimensions == (name,)
                    and np.array_equal(finite(wet[name]), finite(src[name])),
                    "Misaligned wet mask")
    levels = range(len(src.dimensions["depth"])) if "depth" in var.dimensions else [None]
    for level in levels:
        for key, _ in sections(var, level):
            # The wet mask has no time axis. Remove only the singleton time.
            data = np.ma.asarray(var[key])[0]
            require(np.isfinite(data.compressed()).all(), "Nonfinite unmasked field")
            if field == "model_count":
                require(not np.ma.is_masked(data) and np.isin(data, range(contributors + 1)).all(),
                        "Invalid contributor count")
            if wet is not None:
                flags = wet["wet"][key[1:]]
                require(not np.ma.is_masked(flags) and np.isin(flags, [0, 1]).all(), "Invalid wet mask")
                dry = flags == 0
                require(np.all(data[dry] == 0) if field == "model_count"
                        else np.ma.getmaskarray(data)[dry].all(), "Values on dry cells")


# ==============================================================================
#  3. Reserve a new private tree and record completion only after full readback
# ==============================================================================

def copy_checked(local, source, target, digest):
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as incoming, target.open("xb") as outgoing:
        shutil.copyfileobj(incoming, outgoing, length=4 * 1024**2)
    local.observer.read(target, digest, product=True)


def extract(local, work, product, full, mask):
    item = product["source"]
    with ExitStack() as stack:
        src = stack.enter_context(nc.Dataset(full))
        field = check_source(src, item)
        wet = stack.enter_context(nc.Dataset(mask)) if mask is not None else None
        if wet is not None:
            check_axes(wet, item)
        members = local.products[item["variable"]]["model_members"].split("|")
        check_values(src, field, wet, len(members))
        for level, entry in enumerate(product["slices"]):
            path = work / DEPTHS / entry["netcdf"]
            if entry["depth_m"] is None:
                copy_checked(local, full, path, item["sha256"])
            else:
                require(item["native_depths_m"][level] == entry["depth_m"], "Depth index drift")
                path.parent.mkdir(parents=True, exist_ok=True)
                write_level(src, path, field, level)
                check_level(src, path, field, level)
            entry["sha256"] = local.observer.read(path, product=True)


def reserve(destination, *inputs):
    """Create a fresh private attempt outside all source trees."""
    parent = destination.parent
    require(destination.name not in ("", "..") and destination.is_absolute()
            and parent.resolve(strict=True) == parent and parent.is_dir()
            and parent.stat().st_uid == os.getuid() and not parent.stat().st_mode & 0o077,
            "Choose a new directory under an owned private parent")
    require(all(not destination.is_relative_to(root) for root in inputs if root is not None),
            "Do not write under any input tree")
    destination.mkdir(mode=0o700)


def seal(destination, name, report):
    """Only complete attempts acquire a final record. Never replace one."""
    pending = destination / ".pending"
    with pending.open("x") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    record = destination / name
    # No replacement, even if an unexpected record appears after reconciliation.
    os.link(pending, record)
    pending.unlink()
    return record


def organise(local, root, source_list, pin, destination, layout="curated", mask_root=None):
    """Never accept a caller-edited plan or reuse a directory from a prior attempt."""
    require("DRY_RUN" not in os.environ, "Use delivery for a read-only preview")
    plan = build(local, root, source_list, pin, layout=layout)
    masks = {p["source"]["mask_sha256"] for p in plan["originals"]} - {None}
    if masks:
        require(mask_root is not None, "Provide the reviewed wet masks")
        reconcile(mask_root, {Path(d + ".nc") for d in masks})
    else:
        require(mask_root is None, "Unexpected mask root")

    reserve(destination, root, mask_root)
    targets = {}
    for digest in sorted(masks):
        path = Path("masks", digest + ".nc")
        source = mask_root / path.name
        local.observer.read(source, digest, product=True)
        copy_checked(local, source, destination / path, digest)
        targets[path] = digest

    for product in plan["originals"]:
        item = product["source"]
        path = Path(ORIGINAL, product["original"])
        full = destination / path
        copy_checked(local, root / product["input"], full, item["sha256"])
        targets[path] = item["sha256"]
        mask = destination / "masks" / (item["mask_sha256"] + ".nc") if item["mask_sha256"] else None
        extract(local, destination, product, full, mask)
        for entry in product["slices"]:
            targets[Path(DEPTHS, entry["netcdf"])] = entry["sha256"]

    reconcile(destination, set(targets))
    for path, digest in targets.items():
        local.observer.read(destination / path, digest, product=True)
    for digest in masks:
        local.observer.read(mask_root / (digest + ".nc"), digest, product=True)
    build(local, root, source_list, pin, layout=layout)

    # An interrupted directory without the final record is incomplete. No
    # external reader, release pointer or recovery state consumes this record.
    plan.update(scope="private NetCDF readback only", scientific_approval=False,
                netcdf4_version=nc.__version__, numpy_version=np.__version__)
    record = seal(destination, "netcdf-review.json", plan)
    return dict(review=str(record), sha256=local.observer.read(record, product=True),
                originals=len(plan["originals"]), slices=sum(len(p["slices"]) for p in plan["originals"]),
                production_enabled=False, scientific_approval=False, publish=False)
