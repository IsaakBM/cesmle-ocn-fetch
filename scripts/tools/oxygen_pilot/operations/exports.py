#!/usr/bin/env python3
# ==============================================================================
#  Regenerate selected oxygen exports in a private staging directory
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Select one published source, resolution and product family per task
#    - Use the project writers with round-trip precision for CSV exports
#    - Verify decoded values and write a manifest for release review
#
#  Usage
#    python3 operations/exports.py plan 8
#    python3 operations/exports.py stage --help
# ==============================================================================

"""Build private derivatives. The shared production manifests are never modified."""

import argparse
import csv
import os
from pathlib import Path
import shutil
import subprocess
import sys

import netCDF4 as nc
import numpy as np

from common import HERE, ROOT, b, p, require, receipt, indices, private_out, write_json

# ==============================================================================
# Standard export workers
# ==============================================================================

TOOLS = HERE / "workers" if (HERE / "workers").is_dir() else ROOT.parent
WORKERS = {
    "split": "split_ocean_downscaling_products_by_depth.sh",
    "aggregate": "aggregate_ocean_downscaling_products_by_depth_bins.sh",
    "tif": "export_ocean_downscaling_products_to_geotiff.sh",
    "parquet": "export_ocean_downscaling_products_to_parquet.sh",
    "csv": "export_ocean_downscaling_products_bydepth_to_csv.sh",
    "viewer": "stage_ocean_downscaling_sample_products.sh",
    "cog": "create_cog_sample_products.sh",
}
FAMILIES = ("depths", "bydepth", "layers", "pelagic")


def sources(i):
    return {
        k: v
        for k, v in b.targets(p.SB5, b.GROUPS[i]).items()
        if k.endswith(("/0p05", "/0p25", *b.STATS))
    }


def formats(key, family, token):
    choices = ["nc", "tif", "parquet"]
    if family == "bydepth":
        choices.append("csv")
    if (
        not token
        and family in ("depths", "layers")
        and "0p05" in key
        and not key.endswith("model_count")
    ):
        choices.extend(["viewer", "cog"])
    return choices


def worker(out, step, **settings):
    """Use a clean environment with every data root set inside the task."""
    python = os.environ.get("EXPORT_PYTHON", sys.executable)
    env = dict(
        PATH=os.environ["PATH"],
        HOME=str(out),
        TMPDIR=str(out),
        TMP_DIR=str(out / ("tmp-" + step)),
        GDAL_PAM_ENABLED="NO",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHON=python,
        PARQUET_PYTHON=python,
        GEOTIFF_PYTHON=python,
        OVERWRITE="no",
        NPROC="1",
        SLURM_CPUS_PER_TASK="1",
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
        PYTHONPATH=os.environ.get("PYTHONPATH", ""),
    )
    env.update({k: str(v) for k, v in settings.items()})
    print("[START]", step, flush=True)
    with (out / (step + ".log")).open("x") as log:
        subprocess.run(
            ["bash", str(TOOLS / WORKERS[step])],
            env=env,
            cwd=out,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
        )


# ==============================================================================
# Independent decoding checks
# ==============================================================================


def table_check(file, values, field, x, y):
    """Compare coordinates and values in chunks against the source grid."""
    if file.suffix == ".csv":
        import pandas as pd

        chunks = pd.read_csv(file, chunksize=100000)
    else:
        import pyarrow.parquet as pq

        def parquet_batches():
            # Open a local stream directly when GDAL also loads an Arrow filesystem provider.
            with file.open("rb") as stream:
                for batch in pq.ParquetFile(stream).iter_batches():
                    yield batch.to_pandas()

        chunks = parquet_batches()
    valid = np.flatnonzero(np.isfinite(values))
    pos = 0
    for frame in chunks:
        require(frame.columns[-1].startswith(field + "_"), "Wrong table variable")
        index = valid[pos : pos + len(frame)]
        np.testing.assert_allclose(frame.x, x[index % len(x)], atol=1e-6)
        np.testing.assert_allclose(frame.y, y[index // len(x)], atol=1e-6)
        np.testing.assert_allclose(frame.iloc[:, -1], values.ravel()[index], atol=1e-6, rtol=1e-6)
        pos += len(frame)
    require(pos == len(valid), "Incomplete table")


def decode(path, values, field, x, y, cog=False):
    from osgeo import gdal

    gdal.UseExceptions()
    ds = gdal.Open(str(path))
    if cog:
        require(ds.GetMetadataItem("LAYOUT", "IMAGE_STRUCTURE") == "COG", "Wrong raster layout")
    band = ds.GetRasterBand(1)
    raw = band.ReadAsArray()
    scale = float(ds.GetMetadataItem("scale_factor"))
    require(ds.GetMetadataItem("variable") == field and scale > 0, "Incorrect raster field")
    left, dx, rx, top, ry, dy = ds.GetGeoTransform()
    require(dx > 0 and dy < 0 and rx == ry == 0, "Wrong orientation")
    np.testing.assert_allclose(left + (np.arange(len(x)) + 0.5) * dx, x, atol=1e-5)
    np.testing.assert_allclose(top + (np.arange(len(y)) + 0.5) * dy, np.sort(y)[::-1], atol=1e-5)
    got = np.where(raw == band.GetNoDataValue(), np.nan, raw.astype(float) / scale)
    np.testing.assert_allclose(
        got, values[::-1] if y[0] < y[-1] else values, atol=0.51 / scale, rtol=0
    )


# ==============================================================================
# Private regeneration and verification
# ==============================================================================


def generate(out, source, relative, family, selected, expected):
    out = out.resolve()
    require(p.sha(source) == expected, "Source changed since publication")
    raw = out / "ocean_downscaling_products"
    copy = raw / relative
    copy.parent.mkdir(parents=True)
    shutil.copy2(source, copy)
    require(p.sha(copy) == expected, "Staging checksum mismatch")
    ncroot = out / ("ocean_downscaling_products_" + family)
    tif = Path(str(ncroot) + "_geotiff")
    parquet = Path(str(ncroot) + "_parquet")
    text = Path(str(ncroot) + "_txt")
    viewer = out / "ocean_downscaling_sample_products_geotiff"
    cog = out / "ocean_downscaling_sample_products_cog"
    field = "model_count" if "model_count" in relative.parts else "o2"
    with nc.Dataset(copy) as ds:
        first = next(
            k for k, v in ds.variables.items() if "depth" in v.dimensions and len(v.dimensions) == 4
        )
        require(first == field, "Scientific variable must precede support flags")
        levels = ds["depth"][:]
    # The tree contains exactly one checked oxygen source. The legacy variable
    # selector reads the scenario slot for this member-directory layout.
    options = dict(IN_ROOT=raw, OUT_ROOT=ncroot, VARS="auto")
    if family in ("depths", "bydepth"):
        worker(out, "split", MAX_DEPTH_M="600" if family == "depths" else "all", **options)
    else:
        worker(out, "aggregate", BIN_SET="fine" if family == "layers" else "pelagic", **options)
    products = list(ncroot.rglob("*.nc"))
    require(products, "Empty export")
    if family in ("depths", "bydepth"):
        require(
            len(products) == sum(z <= 600 or family == "bydepth" for z in levels),
            "Missing depth slice",
        )
    for name, dest in (("tif", tif), ("parquet", parquet), ("csv", text)):
        if name in selected:
            worker(out, name, IN_ROOT=ncroot, OUT_ROOT=dest)
    if "viewer" in selected:
        worker(
            out,
            "viewer",
            STAGE_ROOT=viewer,
            PRODUCT_FAMILIES=family,
            DRY_RUN="no",
            LAYERS_SOURCE_ROOT=tif,
            PELAGIC_SOURCE_ROOT=tif,
            DEPTHS_SOURCE_ROOT=tif,
        )
    if "cog" in selected:
        # Whole-catalogue row expectations do not apply to a private subset.
        # Decode every COG and compare its contents with the NetCDF below.
        manifests = viewer / "manifests"
        other = "layers" if family == "depths" else "depths"
        # A single family has a zero-row companion manifest in this private tree.
        with (manifests / "geotiff_manifest.csv").open() as stream:
            header = next(csv.reader(stream))
        with (manifests / (other + "_geotiff_manifest.csv")).open("x", newline="") as stream:
            csv.writer(stream).writerow(header)
        worker(
            out,
            "cog",
            SOURCE_ROOT=viewer,
            COG_ROOT=cog,
            VALIDATE="no",
            WRITE_MANIFESTS="yes",
            EXPECT_LAYERS_ROWS=len(products) if family == "layers" else 0,
            EXPECT_DEPTHS_ROWS=len(products) if family == "depths" else 0,
            EXPECT_COMBINED_ROWS=len(products),
        )
    os.environ["GDAL_PAM_ENABLED"] = "NO"
    for file in products:
        rel = file.relative_to(ncroot)
        with nc.Dataset(file) as ds:
            values = b.array(ds[field], ...).squeeze()
            x, y = ds["lon"][:], ds["lat"][:]
            require(values.shape == (len(y), len(x)), "Unexpected grid")
            for kind, dest in (("csv", text), ("parquet", parquet)):
                if kind in selected:
                    table_check(dest / rel.with_suffix("." + kind), values, field, x, y)
            raster = rel.with_suffix(".tif")
            if "tif" in selected:
                decode(tif / raster, values, field, x, y)
            if "viewer" in selected:
                require(
                    p.sha(viewer / family / raster) == p.sha(tif / raster), "Viewer copy mismatch"
                )
            if "cog" in selected:
                decode(cog / family / raster, values, field, x, y, True)
    require(p.sha(source) == expected, "Source changed during generation")
    payload = {
        str(f.relative_to(out)): p.sha(f)
        for root in (ncroot, tif, parquet, text, viewer, cog)
        for f in root.rglob("*")
        if f.is_file()
    }
    # Map each staged file to its existing counterpart for review. A missing
    # path never authorizes creation or deletion in the shared tree.
    with (out / "destinations.csv").open("x", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["relative_path", "status", "candidate_sha256"])
        for name, digest in sorted(payload.items()):
            target = p.SB5 / name
            if name.endswith("_manifest.csv"):
                status = "MERGE_REQUIRED"
            elif not source.is_relative_to(p.SB5):
                status = "LOCAL_TEST"
            else:
                try:
                    target.lstat()
                    status = (
                        "REVIEW_EXISTING"
                        if target.is_file() and not target.is_symlink()
                        else "UNSAFE"
                    )
                except OSError:
                    status = "UNCONFIRMED"
            writer.writerow([name, status, digest])
    write_json(
        out / "verified.json",
        dict(source=str(source), sha256=expected, formats=selected, outputs=payload),
    )
    print("[PASS ]", len(products), "NetCDF products checked. Private stage only.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("plan").add_argument("groups")
    a = sub.add_parser("stage")
    a.add_argument("index", type=int, choices=range(len(b.GROUPS)), metavar="INDEX")
    a.add_argument("key")
    a.add_argument("family", choices=FAMILIES)
    a.add_argument("out", type=Path)
    a.add_argument(
        "--formats",
        nargs="+",
        choices=["nc", "tif", "parquet", "csv", "viewer", "cog"],
        default=["nc"],
    )
    args = parser.parse_args()
    if args.action == "plan":
        for i in indices(args.groups):
            for key in sources(i):
                for family in FAMILIES:
                    print(i, key, family, ",".join(formats(key, family, b.GROUPS[i][2])), sep="\t")
        return
    i = args.index
    report = receipt(i)
    src = sources(i)[args.key]
    require(str(src) in report["pending_exports"], "Unlisted source")
    chosen = set(args.formats) | {"nc"}
    if "cog" in chosen:
        chosen.add("viewer")
    if "viewer" in chosen:
        chosen.add("tif")
    require(
        chosen <= set(formats(args.key, args.family, b.GROUPS[i][2])),
        "Unsupported export selection",
    )
    generate(
        private_out(args.out),
        src,
        src.relative_to(p.SB5 / "ocean_downscaling_products"),
        args.family,
        sorted(chosen),
        report["outputs"][args.key],
    )


if __name__ == "__main__":
    main()
