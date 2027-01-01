# ==============================================================================
#  Reconcile Step 2 evidence and build one private set of checked derivatives
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Offline review only.
#
#  Imported by scripts/ocean_pipeline.py derivatives. See docs/phase5_delivery.md.
#  Read pinned NetCDF files. Write to a new private directory only.
#  No source modification, scheduler, catalogue switch or viewer deployment.
# ==============================================================================

"""Check every source, slice, derivative and manifest before recording completion."""

from contextlib import ExitStack
import csv
import json
import os
from pathlib import Path

import netCDF4 as nc
import numpy as np
from osgeo import gdal, ogr, osr

from . import paper_formats as formats
from . import paper_netcdf as netcdf
from paper_delivery import digest, reconcile, selection
from paper_selection import require


TIFF = netcdf.DEPTHS + "_geotiff"
TABLE = netcdf.DEPTHS + "_parquet"
STAGE = "ocean_downscaling_sample_products_geotiff"
COG = "ocean_downscaling_sample_products_cog"
REVIEW = Path("netcdf-review.json")


# ==============================================================================
#  1. Rebuild the expected paths, groups and scientific gates independently
# ==============================================================================

def verify_tree(local, root, expected):
    reconcile(root, set(expected))
    for path, pin in expected.items():
        local.observer.read(root / path, pin, product=True)


def code_hashes(local):
    """Record the actual local planner and writer bytes, including uncommitted work."""
    scripts = Path(__file__).resolve().parents[1]
    names = ("ocean_pipeline.py", "lib/paper_delivery.py", "lib/paper_selection.py",
             "lib/paper_workflow.py", "lib/paper_netcdf.py", "lib/paper_formats.py",
             "lib/paper_derivatives.py")
    return {name: local.observer.read(scripts / name, product=True) for name in names}


def inputs(local, root, review_pin, listing, list_pin):
    observer = local.observer
    observer.private(root)
    require(digest(review_pin), "Missing Step 2 review fingerprint")
    observer.read(root / REVIEW, review_pin, product=True)
    raw = (root / REVIEW).read_bytes()
    require(observer.sha(raw) == review_pin, "Changed Step 2 record")
    report = json.loads(raw, object_pairs_hook=observer.unique)
    require(isinstance(report, dict) and report.get("layout") in ("curated", "downscaled"),
            "Unexpected NetCDF review")
    plan = selection(local, listing, list_pin, report["layout"])
    plan.update(scope="private NetCDF readback only", scientific_approval=False)
    for key in ("netcdf4_version", "numpy_version"):
        require(isinstance(report.get(key), str) and report[key], "Missing software provenance")
        plan[key] = report[key]

    # Only import slice hashes from the pinned report. Derive every path
    # from the independently pinned selection, including the viewer subset.
    expected = {REVIEW: review_pin}
    records = report.get("originals")
    require(isinstance(records, list) and len(records) == len(plan["originals"]), "Wrong source count")
    for product, recorded in zip(plan["originals"], records):
        item = product["source"]
        expected[Path(netcdf.ORIGINAL, product["original"])] = item["sha256"]
        if item["mask_sha256"]:
            expected[Path("masks", item["mask_sha256"] + ".nc")] = item["mask_sha256"]
        require(isinstance(recorded, dict) and isinstance(recorded.get("slices"), list)
                and len(product["slices"]) == len(recorded["slices"]), "Wrong slice count")
        for entry, previous in zip(product["slices"], recorded["slices"]):
            require(isinstance(previous, dict) and digest(previous.get("sha256")), "Missing slice pin")
            entry["sha256"] = previous["sha256"]
            expected[Path(netcdf.DEPTHS, entry["netcdf"])] = entry["sha256"]
    require(observer.encode(plan) == observer.encode(report), "NetCDF review differs from selection")
    verify_tree(local, root, expected)
    return plan, expected


# ==============================================================================
#  2. Read the same checked NetCDF for each format and verify after closing
# ==============================================================================

def provenance(plan, product, entry, ds, field):
    item = product["source"]
    start, end = netcdf.interval(item)
    depth = entry["depth_m"]
    if depth is None:
        depth = "mixed_layer" if field == "mlotst" else "surface"
    mask = item["mask_sha256"]
    return dict(generation=plan["generation"], source_list_sha256=plan["source_list_sha256"],
                original_file=str(Path(netcdf.ORIGINAL, product["original"])),
                original_sha256=item["sha256"], source_file=str(Path(netcdf.DEPTHS, entry["netcdf"])),
                slice_sha256=entry["sha256"], validation_sha256=item["validation_sha256"],
                mask_sha256=mask, mask_file=f"masks/{mask}.nc" if mask else None,
                product_type="depths", family="baseline" if item["model"] == "baseline" else "future",
                model=item["model"], realization=item["member"], scenario=item["scenario"],
                variable=field, variable_key=item["variable"], units=item["units"], depth=depth,
                depth_units=ds["depth"].units if entry["depth_m"] is not None else None,
                crs="EPSG:4326", x_units=ds["lon"].units, y_units=ds["lat"].units,
                window=item["window"], resolution=item["grid"], period=item["period"],
                group=product["group"], calendar=ds["time"].calendar,
                time_start=start.date().isoformat(), time_end=end.date().isoformat())


def produce(local, work, root, plan, product, tables, files):
    item = product["source"]
    with ExitStack() as stack:
        src = stack.enter_context(nc.Dataset(root / netcdf.ORIGINAL / product["original"]))
        field = netcdf.check_source(src, item)
        wet = None
        if item["mask_sha256"]:
            path = Path("masks", item["mask_sha256"] + ".nc")
            if path not in files:
                netcdf.copy_checked(local, root / path, work / path, item["mask_sha256"])
                files[path] = item["mask_sha256"]
            wet = stack.enter_context(nc.Dataset(work / path))
            netcdf.check_axes(wet, item)
        contributors = local.products[item["variable"]]["model_members"].split("|")
        netcdf.check_values(src, field, wet, len(contributors))

        for level, entry in enumerate(product["slices"]):
            source = root / netcdf.DEPTHS / entry["netcdf"]
            if entry["depth_m"] is None:
                require(entry["sha256"] == item["sha256"], "Surface differs from original")
                index = None
            else:
                index = level
                netcdf.check_level(src, source, field, index)
            with nc.Dataset(source) as ds:
                info = provenance(plan, product, entry, ds, field)
                encoding = formats.representation(ds, field)
                info.update(valid_cells=encoding["valid_cells"], valid_zeros=encoding["valid_zeros"])
                raster = dict(info, **encoding)
                tif = Path(TIFF, entry["geotiff"])
                table = Path(TABLE, entry["parquet"])
                for path in (tif, table):
                    (work / path).parent.mkdir(parents=True, exist_ok=True)

                formats.write_raster(ds, work / tif, raster)
                formats.verify_raster(ds, work / tif, raster)
                files[tif] = local.observer.read(work / tif, product=True)
                tables[TIFF].append(dict(raster, geotiff_file=str(tif), sha256=files[tif]))

                formats.write_table(ds, work / table, info, wet, index)
                formats.verify_table(ds, work / table, info, wet, index)
                files[table] = local.observer.read(work / table, product=True)
                tables[TABLE].append(dict(info, parquet_file=str(table), sha256=files[table],
                                          columns="|".join(formats.schema(info))))

                if product["viewer"]:
                    relative = Path("depths", entry["geotiff"])
                    staged = Path(STAGE, relative)
                    netcdf.copy_checked(local, work / tif, work / staged, files[tif])
                    files[staged] = files[tif]
                    cog = Path(COG, relative)
                    (work / cog).parent.mkdir(parents=True, exist_ok=True)
                    formats.write_cog(work / staged, work / cog)
                    formats.verify_raster(ds, work / cog, raster, cog=True)
                    files[cog] = local.observer.read(work / cog, product=True)
                    for family, output in ((STAGE, staged), (COG, cog)):
                        tables[family].append(dict(
                            raster, geotiff_file=str(output), staged_file=str(output),
                            source_relative_path=entry["geotiff"], staged_relative_path=str(relative),
                            source_geotiff_sha256=files[tif], sha256=files[output],
                        ))


# ==============================================================================
#  3. Match manifests to both the reviewed plan and the completed files
# ==============================================================================

def manifest(path, keys, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)


def manifests(local, work, plan, tables, files):
    slices = [s for p in plan["originals"] for s in p["slices"]]
    checksums = {}
    for family, rows in tables.items():
        column = "parquet_file" if family == TABLE else "geotiff_file"
        expected = plan["viewer_paths"] if family in (STAGE, COG) else [
            s["parquet" if family == TABLE else "geotiff"] for s in slices]
        require(len(rows) == len(set(expected)) == len(expected)
                and {r[column] for r in rows} == {str(Path(family, p)) for p in expected},
                f"Missing or duplicate {family} manifest entries")
        rows.sort(key=lambda r: r[column])
        for row in rows:
            require(files[Path(row[column])] == row["sha256"], "Manifest digest mismatch")
        if family in (STAGE, COG):
            keys = list(tables[TIFF][0]) + ["staged_file", "source_relative_path",
                                           "staged_relative_path", "source_geotiff_sha256"]
            paths = [Path(family, "manifests", name) for name in
                     ("depths_geotiff_manifest.csv", "geotiff_manifest.csv")]
        else:
            keys = list(rows[0])
            paths = [Path(family, "parquet_manifest.csv" if family == TABLE else "geotiff_manifest.csv")]

        for path in paths:
            manifest(work / path, keys, rows)
            with (work / path).open(newline="", encoding="utf-8") as stream:
                reader = csv.DictReader(stream, strict=True)
                require(reader.fieldnames == keys, "Changed manifest columns")
                for row in rows:
                    expected_row = {k: "" if v is None else str(v) for k, v in row.items()}
                    require(next(reader, None) == expected_row, "Changed manifest contents")
                require(next(reader, None) is None, "Trailing manifest records")
            files[path] = local.observer.read(work / path, product=True)
            checksums[str(path)] = files[path]
        require(files[paths[0]] == files[paths[-1]], "Combined and depths manifests disagree")
    return checksums


def export(local, netcdf_root, review_sha256, source_list, source_sha256, destination):
    """Build a fresh private attempt. Never recover, publish or switch a catalogue."""
    require("DRY_RUN" not in os.environ, "Use delivery for a read-only preview")
    parquet = formats.check_drivers()
    scripts = code_hashes(local)
    plan, expected = inputs(local, netcdf_root, review_sha256, source_list, source_sha256)
    netcdf.reserve(destination, netcdf_root)
    tables = {name: [] for name in (TIFF, TABLE, STAGE, COG)}
    files = {}
    with gdal.ExceptionMgr(), ogr.ExceptionMgr(), osr.ExceptionMgr(), gdal.config_options(
            {"GDAL_PAM_ENABLED": "NO", "PROJ_NETWORK": "OFF"}):
        for product in plan["originals"]:
            produce(local, destination, netcdf_root, plan, product, tables, files)

    hashes = manifests(local, destination, plan, tables, files)
    verify_tree(local, destination, files)
    verify_tree(local, netcdf_root, expected)
    local.observer.read(source_list, source_sha256)
    require(code_hashes(local) == scripts, "Changed delivery code")
    report = dict(scope="private derivative readback only", production_enabled=False, publish=False,
                  scientific_approval=False, generation=plan["generation"], evidence=local.binding,
                  netcdf_review_sha256=review_sha256, source_list_sha256=source_sha256,
                  gdal=gdal.VersionInfo("RELEASE_NAME"), netcdf4=nc.__version__, numpy=np.__version__,
                  parquet=parquet, scripts=scripts, manifests=hashes, slices=len(tables[TIFF]),
                  viewer_paths=plan["viewer_paths"])
    record = netcdf.seal(destination, "derivative-review.json", report)
    return dict(review=str(record), sha256=local.observer.read(record, product=True),
                slices=report["slices"], viewer=len(plan["viewer_paths"]), publish=False,
                scientific_approval=False, production_enabled=False)
