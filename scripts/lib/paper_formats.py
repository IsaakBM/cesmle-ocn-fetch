# ==============================================================================
#  Encode and independently reopen private raster and tabular ocean products
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. No publication or scientific approval.
#
#  Imported by paper_derivatives. Write only new files in its private attempt.
#  See docs/phase5_delivery.md for encoding choices and offline checks.
# ==============================================================================

"""Read the verified NetCDF slice for every format. Never tabulate a rounded raster."""

from contextlib import contextmanager
import re

import numpy as np
from osgeo import gdal, ogr, osr
from osgeo_utils.samples.validate_cloud_optimized_geotiff import validate as validate_cog

from paper_selection import require

try:
    import pyarrow as pa
except ModuleNotFoundError as exc:
    if exc.name != "pyarrow":
        raise
    pa = None
else:
    import pyarrow.parquet as pq


# ==============================================================================
#  1. Select the representation before comparing any derivative
# ==============================================================================

BATCH = 65536
BLOCK = 256
CENTRE_ATOL = 2e-5


def strips(ds, field):
    """Limit decoded working arrays to a small number of complete source rows."""
    var = ds[field]
    rows = max(1, BATCH // var.shape[-1])
    for start in range(0, var.shape[-2], rows):
        stop = min(start + rows, var.shape[-2])
        data = np.ma.asarray(var[0, start:stop, :], dtype=np.float64)
        valid = ~np.ma.getmaskarray(data)
        require(np.isfinite(data.data[valid]).all(), "Invalid decoded data")
        yield start, stop, data.data, valid


def representation(ds, field):
    # The existing physical-field writer uses a multiplier of 100. Counts
    # are dimensionless integers. Other scientific methods remain held.
    require(field in ("thetao", "so", "uo", "vo", "zos", "siconc", "mlotst", "model_count"),
            "Unreviewed raster scale")
    scale = 1 if field == "model_count" else 100
    maximum = cells = zeros = 0
    for _, _, data, valid in strips(ds, field):
        values = data[valid]
        cells += int(values.size)
        zeros += int(np.count_nonzero(values == 0))
        maximum = max(maximum, np.rint(np.max(abs(values), initial=0) * scale))
    require(maximum <= 2147483647, "Encoded value exceeds signed raster range")
    dtype = "int16" if maximum <= 32767 else "int32"
    return dict(encoded_dtype=dtype, nodata=int(np.iinfo(dtype).min), scale_factor=scale,
                offset=0, valid_cells=cells, valid_zeros=zeros)


def coordinates(ds):
    return tuple(np.asarray(ds[name][:], dtype=np.float64) for name in ("lon", "lat"))


def raster_tags(info):
    keys = ("variable", "units", "scale_factor", "offset", "source_file", "slice_sha256",
            "period", "window", "depth", "generation", "calendar", "time_start", "time_end",
            "mask_sha256", "model", "realization", "scenario", "variable_key", "resolution",
            "depth_units", "x_units", "y_units")
    tags = {key: str(info[key]) for key in keys if info[key] is not None}
    tags["decode_formula"] = "real_value = stored_value / scale_factor"
    return tags


# ==============================================================================
#  2. Store north-up EPSG:4326 pixels with one reserved signed NoData code
# ==============================================================================

def write_raster(ds, path, info):
    x, y = coordinates(ds)
    step = float(info["resolution"].replace("p", "."))
    dtype = gdal.GDT_Int16 if info["encoded_dtype"] == "int16" else gdal.GDT_Int32
    options = ["TILED=YES", "COMPRESS=DEFLATE", "PREDICTOR=2", "BIGTIFF=IF_SAFER",
               f"BLOCKXSIZE={BLOCK}", f"BLOCKYSIZE={BLOCK}"]
    with gdal.GetDriverByName("GTiff").Create(str(path), len(x), len(y), 1, dtype, options) as dst:
        crs = osr.SpatialReference()
        crs.ImportFromEPSG(4326)
        dst.SetSpatialRef(crs)
        dst.SetGeoTransform((x.min() - step / 2, step, 0, y.max() + step / 2, 0, -step))
        dst.SetMetadata(raster_tags(info))
        band = dst.GetRasterBand(1)
        band.SetNoDataValue(info["nodata"])
        band.SetUnitType(info["units"])
        for start, stop, data, valid in strips(ds, info["variable"]):
            codes = np.full(data.shape, info["nodata"], dtype=info["encoded_dtype"])
            codes[valid] = np.rint(data[valid] * info["scale_factor"]).astype(codes.dtype)
            if x[0] > x[-1]:
                codes = codes[:, ::-1]
            if y[0] < y[-1]:
                codes = codes[::-1]
                start = len(y) - stop
            band.WriteArray(np.ascontiguousarray(codes), 0, start)


def write_cog(source, target):
    options = ["COMPRESS=DEFLATE", f"BLOCKSIZE={BLOCK}", "RESAMPLING=NEAREST",
               "OVERVIEWS=IGNORE_EXISTING", "BIGTIFF=IF_SAFER"]
    with gdal.Translate(str(target), str(source), format="COG", creationOptions=options) as result:
        require(result is not None, "COG conversion failed")


def verify_raster(ds, path, info, *, cog=False):
    x, y = coordinates(ds)
    with gdal.OpenEx(str(path), gdal.OF_RASTER, allowed_drivers=["GTiff"]) as raster:
        require((raster.RasterCount, raster.RasterXSize, raster.RasterYSize) == (1, len(x), len(y)),
                "Wrong raster dimensions")
        crs = raster.GetSpatialRef()
        require(crs is not None and crs.IsGeographic() and crs.GetAuthorityCode(None) == "4326",
                "Wrong raster CRS")
        west, dx, rx, north, ry, dy = raster.GetGeoTransform()
        require(dx > 0 and dy < 0 and rx == ry == 0
                and np.allclose(west + (np.arange(len(x)) + 0.5) * dx, np.sort(x), rtol=0, atol=CENTRE_ATOL)
                and np.allclose(north + (np.arange(len(y)) + 0.5) * dy, np.sort(y)[::-1],
                                rtol=0, atol=CENTRE_ATOL), "Wrong raster centres or orientation")
        tags = raster.GetMetadata()
        require(all(tags.get(k) == v for k, v in raster_tags(info).items()), "Raster metadata mismatch")
        band = raster.GetRasterBand(1)
        if cog:
            warnings, errors, _ = validate_cog(raster, check_tiled=True, full_check=True)
            require(not warnings and not errors, f"COG structure failed: {warnings + errors}")
            require(raster.GetMetadataItem("LAYOUT", "IMAGE_STRUCTURE") == "COG"
                    and tuple(band.GetBlockSize()) == (BLOCK, BLOCK)
                    and (max(len(x), len(y)) <= BLOCK or band.GetOverviewCount() > 0),
                    "Invalid COG layout")
        require(band.GetNoDataValue() == info["nodata"] and band.GetUnitType() == info["units"]
                and band.GetScale() in (None, 1) and band.GetOffset() in (None, 0)
                and gdal.GetDataTypeName(band.DataType).lower() == info["encoded_dtype"],
                "Wrong NoData, scale, units or type")
        scale = int(tags["scale_factor"])
        for start, stop, data, valid in strips(ds, info["variable"]):
            row = start if y[0] > y[-1] else len(y) - stop
            pixels = band.ReadAsArray(0, row, len(x), stop - start)
            mask = band.GetMaskBand().ReadAsArray(0, row, len(x), stop - start)
            if y[0] < y[-1]:
                pixels, mask = pixels[::-1], mask[::-1]
            if x[0] > x[-1]:
                pixels, mask = pixels[:, ::-1], mask[:, ::-1]
            require(np.array_equal(mask != 0, valid)
                    and np.array_equal(pixels != info["nodata"], valid), "Changed raster mask")
            decoded = pixels[valid].astype(np.float64) / scale
            expected = data[valid]
            # Half an integer step bounds nearest rounding. Four binary64
            # spacings cover multiply/divide roundoff near an exact half-step.
            tolerance = 0 if scale == 1 else 0.5 / scale + 4 * np.spacing(np.maximum(1, abs(expected)))
            require(np.array_equal(pixels[valid], np.rint(expected * scale))
                    and np.all(abs(decoded - expected) <= tolerance), "Changed raster values")


# ==============================================================================
#  3. Retain original precision and native cell order in bounded Parquet groups
# ==============================================================================

def table_engine():
    """Prefer the frozen environment's Arrow library. Never switch after a failure."""
    if pa is not None:
        require(pa.Codec.is_available("zstd"), "PyArrow lacks ZSTD compression")
        return dict(name="pyarrow", version=pa.__version__)
    require(gdal.GetDriverByName("Parquet") is not None,
            "Parquet needs PyArrow or the GDAL Parquet driver")
    return dict(name="ogr", version=gdal.VersionInfo("RELEASE_NAME"))


def check_drivers():
    require(all(gdal.GetDriverByName(name) for name in ("GTiff", "COG")),
            "GDAL must include GeoTIFF and COG drivers")
    return table_engine()


def schema(info):
    unit = re.sub(r"[^A-Za-z0-9+-]", "", info["units"].replace("/", "per"))
    fields = {"x": ogr.OFTReal, "y": ogr.OFTReal,
              "depth": ogr.OFTString if isinstance(info["depth"], str) else ogr.OFTReal}
    if info["mask_sha256"]:
        fields["wet"] = ogr.OFTInteger
    fields[info["variable"] + "_" + unit] = (
        ogr.OFTInteger if info["variable"] == "model_count" else ogr.OFTReal)
    return fields


def wet_strip(wet, index, start, stop):
    if index is None:
        return wet["wet"][start:stop, :]
    return wet["wet"][index, start:stop, :]


def arrow_schema(fields):
    types = {ogr.OFTReal: pa.float64(), ogr.OFTInteger: pa.int32(), ogr.OFTString: pa.string()}
    return pa.schema([(name, types[kind]) for name, kind in fields.items()])


def write_arrow(ds, path, info, wet, index):
    """Keep one strip in memory. A fully masked slice still gets a typed footer."""
    x, y = coordinates(ds)
    layout = arrow_schema(schema(info))
    with path.open("xb") as stream, pq.ParquetWriter(stream, layout, compression="zstd") as writer:
        for start, stop, data, valid in strips(ds, info["variable"]):
            r, c = np.nonzero(valid)
            if not len(r):
                continue

            # Use native NetCDF order and precision, including legitimate dry and wet zeros.

            columns = [x[c], y[start + r], np.full(len(r), info["depth"])]
            if wet is not None:
                columns.append(wet_strip(wet, index, start, stop)[r, c])
            columns.append(data[r, c])
            arrays = [pa.array(values, type=field.type, safe=True)
                      for field, values in zip(layout, columns)]
            writer.write_batch(pa.RecordBatch.from_arrays(arrays, schema=layout),
                               row_group_size=BATCH)


def write_table(ds, path, info, wet, index):
    if pa is not None:
        return write_arrow(ds, path, info, wet, index)

    x, y = coordinates(ds)
    fields = schema(info)
    with gdal.GetDriverByName("Parquet").Create(str(path), 0, 0, 0, gdal.GDT_Unknown) as dst:
        layer = dst.CreateLayer("cells", geom_type=ogr.wkbNone,
                                options=[f"ROW_GROUP_SIZE={BATCH}", "COMPRESSION=ZSTD"])
        for key, kind in fields.items():
            require(layer.CreateField(ogr.FieldDefn(key, kind)) == 0, "Cannot create Parquet field")
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetField(2, info["depth"])
        cast = int if info["variable"] == "model_count" else float
        for start, stop, data, valid in strips(ds, info["variable"]):
            if wet is not None:
                flags = wet_strip(wet, index, start, stop)
            for r, c in zip(*np.nonzero(valid)):
                feature.SetFID(-1)
                feature.SetField(0, float(x[c]))
                feature.SetField(1, float(y[start + r]))
                if wet is not None:
                    feature.SetField(3, int(flags[r, c]))
                feature.SetField(len(fields) - 1, cast(data[r, c]))
                require(layer.CreateFeature(feature) == 0, "Cannot append Parquet cell")


def arrow_batches(reader):
    for batch in reader.iter_batches(batch_size=BATCH, use_threads=False):
        require(all(column.null_count == 0 for column in batch.columns), "Incomplete Parquet data")
        columns = {}
        for name, column in zip(batch.schema.names, batch.columns):
            # Match the byte strings returned by the OGR streaming reader.

            if pa.types.is_string(column.type):
                column = column.cast(pa.binary())
            columns[name] = column.to_numpy(zero_copy_only=False)
        yield columns


@contextmanager
def table_batches(path, fields, count):
    if pa is not None:
        # Open locally so GDAL and PyArrow need not register the same file URI handler.

        with path.open("rb") as stream, pq.ParquetFile(stream, pre_buffer=False) as reader:
            require(reader.schema_arrow.equals(arrow_schema(fields))
                    and reader.metadata.num_rows == count, "Parquet schema or row count mismatch")
            yield arrow_batches(reader)
        return

    with gdal.OpenEx(str(path), gdal.OF_VECTOR, allowed_drivers=["Parquet"]) as src:
        layer = src.GetLayer()
        require(src.GetLayerCount() == 1 and layer.GetGeomType() == ogr.wkbNone
                and [(f.GetName(), f.GetType()) for f in layer.schema] == list(fields.items())
                and layer.GetFeatureCount() == count, "Parquet schema or row count mismatch")
        yield iter(layer.GetArrowStreamAsNumPy(
            options=["INCLUDE_FID=NO", f"MAX_FEATURES_IN_BATCH={BATCH}"]))


def verify_table(ds, path, info, wet, index):
    """Read fresh Arrow batches. Their boundaries need not match NetCDF strips."""
    x, y = coordinates(ds)
    fields = schema(info)
    with table_batches(path, fields, info["valid_cells"]) as batches:
        batch = None
        pos = 0
        for start, stop, data, valid in strips(ds, info["variable"]):
            flat = np.flatnonzero(valid)
            if wet is not None:
                flags = wet_strip(wet, index, start, stop)
            while flat.size:
                if batch is None or pos == len(batch["x"]):
                    batch = next(batches, None)
                    require(batch is not None and list(batch) == list(fields)
                            and 0 < len(batch["x"]) <= BATCH
                            and not any(np.ma.is_masked(a) for a in batch.values()), "Incomplete Parquet data")
                    pos = 0
                n = min(len(batch["x"]) - pos, flat.size)
                r, c = np.divmod(flat[:n], len(x))
                expected = [x[c], y[start + r]]
                depth = info["depth"]
                expected.append(np.full(n, depth.encode() if isinstance(depth, str) else depth))
                if wet is not None:
                    expected.append(flags[r, c])
                expected.append(data[r, c])
                for key, values in zip(fields, expected):
                    require(np.array_equal(batch[key][pos:pos+n], values), f"Changed Parquet {key}")
                flat = flat[n:]
                pos += n
        require((batch is None or pos == len(batch["x"])) and next(batches, None) is None,
                "Unexpected trailing Parquet rows")
