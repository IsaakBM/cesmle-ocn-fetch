# ==============================================================================
#  Plan native-depth and surface delivery from a reviewed list of originals
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. No scientific validation or release.
#
#  Imported by scripts/ocean_pipeline.py delivery. Read a private JSON list,
#  local source bytes and optional preview paths. Return a plan without writes.
#  See docs/phase5_delivery.md for the command and input contract.
# ==============================================================================

"""Compare an explicit selection to a dedicated local tree before any export."""

import json
import math
from pathlib import Path
import re
import stat

from paper_selection import method_holds, period_groups, require, viewer_eligible


# ==============================================================================
#  1. Derive original identities independently of the discovered filenames
# ==============================================================================

FIELDS = {
    "variable", "model", "member", "scenario", "window", "grid", "period",
    "role", "units", "native_depths_m", "sha256", "validation_sha256", "mask_sha256",
}


def digest(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)


def original(local, item):
    """Require the approved source role and the writer's exact naming convention."""
    require(isinstance(item, dict) and set(item) == FIELDS, "Unexpected source fields")
    require(all(isinstance(item[k], str) for k in FIELDS - {"native_depths_m", "mask_sha256"}),
            "Invalid source labels")
    variable, grid, period = item["variable"], item["grid"], item["period"]
    model, member = item["model"], item["member"]
    scenario, window = item["scenario"], item["window"]
    row = local.products.get(variable)
    require(row and row["scope"] == "delivery", "Unknown or diagnostic field")
    require(not method_holds(row, grid, [period]), "Scientific route held for review")
    require(digest(item["sha256"]) and digest(item["validation_sha256"]), "Missing source or review pin")
    baseline = model == "baseline"
    ensemble = model == "ensemble"
    count = ensemble and member == "model_count"
    mask = item["mask_sha256"]
    require(digest(mask) or (mask is None and not count), "Missing or malformed mask identity")
    require(item["units"] == ("1" if count else row["output_units"]), "Unexpected output units")

    group = None if baseline else next(iter(period_groups(row, scenario, window, [period])))
    folder, label = "", ""
    if period != "whole":
        folder = "monthly" if period.isdigit() else "seasonal"
        label = ("_month_" if period.isdigit() else "_season_") + period

    if baseline:
        require(member == scenario == "baseline" and window == row["reference_window"]
                and row["baseline"] == "GLORYS12v1", "Invalid baseline")
        parent = Path("baseline", variable, grid, folder)
        name = f"glorys12v1_{variable}_clim{label}_{window}.nc"
    else:
        parent = Path("future", model, member, scenario, variable, window, grid, folder)
        if ensemble:
            require(member in row["outputs"].split("|")[1:] and period == "whole",
                    "Unreviewed ensemble statistic or period")
            name = f"ocean_downscaling_ensemble_{member}_{variable}_{scenario}_{window}_{grid}.nc"
        else:
            require(f"{model}/{member}" in row["model_members"].split("|"), "Unexpected member")
            name = (f"ipcc_esgf_{model}_{scenario}_{member}_to_glorys_{variable}{label}"
                    f"_downscaled_{window}_grid_{grid}_global.nc")
    return parent / name, group, viewer_eligible(grid, period, count), row


# ==============================================================================
#  2. Preserve full fields and select individual native centres through 600 m
# ==============================================================================

def derivatives(row, item, path):
    """The depth label follows the existing splitter. Keep the exact value too."""
    levels = item["native_depths_m"]
    if row["vertical"] == "surface":
        require(item["role"] == "surface" and levels == [], "Expected an unbinned surface")
        return [(None, path)]

    require(item["role"] == "full_depth" and isinstance(levels, list) and levels,
            "Expected a full native depth axis")
    selected = []
    previous = -1
    for z in levels:
        require(type(z) in (float, int) and 0 <= z < math.inf and z > previous,
                "Expected increasing finite native depths in metres")
        previous = z
        if z <= 600:
            token = f"{float(z):08.3f}".replace(".", "p")
            selected.append((z, path.with_name(f"{path.stem}_depth_{token}m.nc")))
    require(selected and len({p for _, p in selected}) == len(selected),
            "No selected native depths or rounded filename collision")
    return selected


def reconcile(root, expected):
    """Walk only a dedicated tree. Reject extra folders, links and aliased files."""
    require(root.is_absolute() and root.resolve(strict=True) == root and root.is_dir(),
            "Expected an absolute canonical directory")
    folders = {parent for name in expected for parent in name.parents}
    found = set()
    seen = set()
    pending = [root]
    while pending:
        for child in pending.pop().iterdir():
            relative = child.relative_to(root)
            info = child.lstat()
            if stat.S_ISDIR(info.st_mode):
                require(relative in folders, f"Unexpected subtree {relative}")
                pending.append(child)
            else:
                key = info.st_dev, info.st_ino
                require(stat.S_ISREG(info.st_mode) and info.st_size > 0 and relative in expected
                        and key not in seen, f"Unexpected, empty or aliased file {relative}")
                seen.add(key)
                found.add(relative)
    require(found == expected, "Missing expected products")


# ==============================================================================
#  3. Bind the reviewed list to content and preview the viewer subset
# ==============================================================================

def input_path(path, layout):
    """Model writers place the grid before the window. Curated trees reverse it."""
    if layout == "curated":
        return path
    require(layout == "downscaled" and path.parts[0] == "future" and path.parts[1] != "ensemble",
            "Raw downscaled trees contain members only")
    _, model, member, scenario, variable, window, grid, *tail = path.parts
    return Path(model, member, scenario, variable, grid, window, *tail)


def selection(local, source_list, pin, layout):
    """Reconstruct all identities without trusting a downstream manifest."""
    require(digest(pin), "Expected an independent source list SHA-256")
    raw = local.observer.read(source_list, pin)
    record = json.loads(raw, object_pairs_hook=local.observer.unique)
    require(isinstance(record, dict) and set(record) == {"generation", "decision", "sources"}
            and record["decision"] == "approved_for_offline_planning"
            and isinstance(record["generation"], str)
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", record["generation"])
            and isinstance(record["sources"], list) and record["sources"], "Invalid delivery list")
    originals = {}
    rasters = set()
    viewer = set()
    for item in record["sources"]:
        path, group, eligible, row = original(local, item)
        source = input_path(path, layout)
        require(source not in originals, "Duplicate scientific identity")
        slices = []
        for z, derivative in derivatives(row, item, path):
            raster = derivative.with_suffix(".tif")
            require(raster not in rasters, "Duplicate raster")
            rasters.add(raster)
            if eligible:
                viewer.add(Path("depths") / raster)
            slices.append(dict(depth_m=z, netcdf=str(derivative), geotiff=str(raster),
                               parquet=str(derivative.with_suffix(".parquet"))))
        originals[source] = dict(source=item, input=str(source), original=str(path), group=group,
                                 viewer=eligible, slices=slices)

    return dict(scope="offline delivery plan only", production_enabled=False, publish=False,
                generation=record["generation"], layout=layout, source_list_sha256=pin, evidence=local.binding,
                environment="ocean-delivery", originals=list(originals.values()),
                viewer_paths=sorted(map(str, viewer)), depths_rows=len(viewer),
                combined_rows=len(viewer), review_required=True)


def build(local, root, source_list, pin, *, stage=None, cog=None, layout="curated"):
    plan = selection(local, source_list, pin, layout)
    originals = {Path(p["input"]): p for p in plan["originals"]}
    reconcile(root, set(originals))
    for path, product in originals.items():
        local.observer.read(root / path, product["source"]["sha256"], product=True)

    require(stage is None or cog is None, "Choose one viewer preview")
    if stage is not None or cog is not None:
        viewer = set(map(Path, plan["viewer_paths"]))
        require(viewer, "No eligible viewer products")
        if stage is not None:
            reconcile(stage, {Path(s["geotiff"]) for p in originals.values() for s in p["slices"]})
        else:
            reconcile(cog, viewer)

    return plan
