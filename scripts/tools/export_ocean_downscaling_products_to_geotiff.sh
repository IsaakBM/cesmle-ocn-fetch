#!/usr/bin/env bash
# ==============================================================================
#  Curated ocean downscaling NetCDF to integer-scaled GeoTIFF exporter
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Read curated individual-depth and surface NetCDF products from a mirrored product tree
#    - Mirror the same structure into a compressed GeoTIFF tree
#    - Encode floating-point values as integer-scaled rasters:
#        stored_value = round(real_value * scale_factor)
#        real_value   = stored_value / scale_factor
#    - Write a manifest that records scale factors, data types, nodata values,
#      units, and source/output files for Shiny/terra use.
#
#  Intended to be run on Slurm-based HPC systems.
# ==============================================================================

#SBATCH -p grit_nodes
#SBATCH --job-name=to_geotiff
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=5
#SBATCH --mem=128G
#SBATCH -t 1-00:00:00
#SBATCH --mail-type=END,FAIL
#SBATCH --mail-user=ibrito@ucsb.edu
#SBATCH --output=/home/sandbox-sparc/cesmle-ocn-fetch/logs/to_geotiff_%j.out
#SBATCH --error=/home/sandbox-sparc/cesmle-ocn-fetch/logs/to_geotiff_%j.err
#SBATCH --chdir=/home/sandbox-sparc/cesmle-ocn-fetch

set -euo pipefail
shopt -s nullglob

# ==============================================================================
# Optional env vars
#   IN_ROOT        : NetCDF input root
#   OUT_ROOT       : mirrored GeoTIFF output root
#   TMP_DIR        : temp / bookkeeping directory
#                    (default: <OUT_ROOT>/tmp_export_geotiff)
#   GEOTIFF_PYTHON : Python interpreter with numpy and xarray available.
#                    GeoTIFF writing uses rasterio, GDAL Python bindings, or
#                    command-line gdal_translate when available.
#                    (default: /home/ibrito/venvs/parquet_export/bin/python)
#   GDAL_TRANSLATE  : gdal_translate executable used when Python GeoTIFF
#                    writers are unavailable
#                    (default: gdal_translate)
#   SCALE_FACTORS  : comma-separated scale overrides, e.g.
#                    thetao=100,so=100,o2=1000,chl=10000
#   DEFAULT_SCALE  : scale factor used when no variable-specific match exists
#                    (default: 100)
#   ENCODE_DTYPE   : auto | int16 | int32
#                    auto -> use Int16 when values fit, otherwise Int32
#                    (default: auto)
#   COMPRESS       : GeoTIFF compression codec
#                    (default: DEFLATE)
#   NPROC          : number of files to process in parallel
#                    (default: SLURM_CPUS_PER_TASK or 5)
#   OVERWRITE      : yes | no
#                    yes -> replace existing outputs
#                    no  -> keep existing outputs
#                    (default: no)
#   FUTURE_UO_UVEL_CM_S_TO_M_S
#                  : yes | no
#                    yes -> convert CESM future rcp85 uo products derived from
#                           POP UVEL from cm/s to m/s before GeoTIFF encoding
#                    (default: yes)
#   FILE_INCLUDE_REGEX
#                  : optional extended regex matched against paths relative to
#                    IN_ROOT, useful for refreshing a subset of products
#   RESOLUTIONS    : auto or space-separated resolution directory names to include
#                    (default: auto)
#   FUTURE_MODELS  : auto or space-separated future top-level branches to include
#                    including IN_ROOT inside a future/model subtree
#                    (default: auto)
#   EXCLUDE_FUTURE_MODELS
#                  : space-separated future top-level branches to exclude
#                    including IN_ROOT inside a future/model subtree
#                    (default: cesm_f09_g16 legacy_downscaled_rcp85; empty clears)
# ==============================================================================
IN_ROOT="${IN_ROOT:-/home/SB5/ocean_downscaling_products_depths}"
OUT_ROOT="${OUT_ROOT:-/home/SB5/ocean_downscaling_products_depths_geotiff}"
for root in "$IN_ROOT" "$OUT_ROOT"; do
  if [[ "$root" =~ /ocean_downscaling_products_(layers|pelagic) ]]; then
    echo "ERROR: Retired vertical product tree: $root" >&2
    exit 1
  fi
done
TMP_DIR="${TMP_DIR:-${OUT_ROOT}/tmp_export_geotiff}"
GEOTIFF_PYTHON="${GEOTIFF_PYTHON:-/home/ibrito/venvs/parquet_export/bin/python}"
GDAL_TRANSLATE="${GDAL_TRANSLATE:-gdal_translate}"
SCALE_FACTORS="${SCALE_FACTORS:-thetao=100,TEMP=100,so=100,SALT=100,uo=100,UVEL=100,vo=100,current_speed=100,o2=1000,O2=1000,chl=10000,CHL=10000}"
DEFAULT_SCALE="${DEFAULT_SCALE:-100}"
ENCODE_DTYPE="${ENCODE_DTYPE:-auto}"
COMPRESS="${COMPRESS:-DEFLATE}"
NPROC="${NPROC:-${SLURM_CPUS_PER_TASK:-5}}"
OVERWRITE="${OVERWRITE:-no}"
FUTURE_UO_UVEL_CM_S_TO_M_S="${FUTURE_UO_UVEL_CM_S_TO_M_S:-yes}"
FILE_INCLUDE_REGEX="${FILE_INCLUDE_REGEX:-}"
RESOLUTIONS="${RESOLUTIONS:-auto}"
FUTURE_MODELS="${FUTURE_MODELS:-auto}"
# Production selection: omit retired branches; retain discovery of new models.
EXCLUDE_FUTURE_MODELS="${EXCLUDE_FUTURE_MODELS-cesm_f09_g16 legacy_downscaled_rcp85}"
read -r -a RESOLUTION_LIST <<< "${RESOLUTIONS}"
read -r -a FUTURE_MODEL_LIST <<< "${FUTURE_MODELS}"
read -r -a EXCLUDE_FUTURE_MODEL_LIST <<< "${EXCLUDE_FUTURE_MODELS}"

contains_word() {
  local needle="$1"
  shift
  local candidate

  for candidate in "$@"; do
    [[ "${candidate}" == "${needle}" ]] && return 0
  done
  return 1
}

include_relative_path() {
  local rel_path="$1"
  local model

  # Recover the model component when IN_ROOT is already inside a future subtree.
  # Keep rel_path used for output layout unchanged outside this filter.
  local selection_path="${MODEL_SELECTION_ROOT}/${rel_path}"
  case "${selection_path}" in
    */future/*) rel_path="future/${selection_path##*/future/}" ;;
    */baseline/*) rel_path="baseline/${selection_path##*/baseline/}" ;;
  esac

  case "${rel_path}" in
    baseline/*)
      return 0
      ;;
    future/*)
      model="${rel_path#future/}"
      model="${model%%/*}"
      if [[ -n "${EXCLUDE_FUTURE_MODELS}" ]] && contains_word "${model}" "${EXCLUDE_FUTURE_MODEL_LIST[@]}"; then
        return 1
      fi
      if [[ "${FUTURE_MODELS}" != "auto" ]] && ! contains_word "${model}" "${FUTURE_MODEL_LIST[@]}"; then
        return 1
      fi
      return 0
      ;;
    *)
      return 0
      ;;
  esac
}

include_resolution_path() {
  local rel_path="$1"
  local part
  local -a path_parts

  [[ "${RESOLUTIONS}" == "auto" ]] && return 0

  IFS='/' read -r -a path_parts <<< "${rel_path}"
  for part in "${path_parts[@]}"; do
    contains_word "${part}" "${RESOLUTION_LIST[@]}" && return 0
  done
  return 1
}

if [[ ! -d "${IN_ROOT}" ]]; then
  echo "ERROR: IN_ROOT does not exist: ${IN_ROOT}"
  exit 1
fi
# Resolve a relative input root once, including direct subtree invocations.
MODEL_SELECTION_ROOT="$(cd "${IN_ROOT}" && pwd -P)"

if [[ ! -x "${GEOTIFF_PYTHON}" ]]; then
  echo "ERROR: GEOTIFF_PYTHON is not executable: ${GEOTIFF_PYTHON}"
  exit 1
fi

case "${ENCODE_DTYPE}" in
  auto|int16|int32) ;;
  *)
    echo "ERROR: ENCODE_DTYPE must be auto, int16, or int32"
    exit 1
    ;;
esac

case "${OVERWRITE}" in
  yes|no) ;;
  *)
    echo "ERROR: OVERWRITE must be yes or no"
    exit 1
    ;;
esac

case "${FUTURE_UO_UVEL_CM_S_TO_M_S}" in
  yes|no) ;;
  *)
    echo "ERROR: FUTURE_UO_UVEL_CM_S_TO_M_S must be yes or no"
    exit 1
    ;;
esac

mkdir -p "${OUT_ROOT}" "${TMP_DIR}"
# Serialize runs sharing a manifest, while retaining parallel file workers.
MANIFEST_LOCK="${OUT_ROOT}/geotiff_manifest.csv.lock"
mkdir "$MANIFEST_LOCK" 2>/dev/null || { echo "ERROR: GeoTIFF manifest locked: $MANIFEST_LOCK" >&2; exit 1; }
RUN_TMP=""
cleanup_manifest_run() {
  [[ -z "$RUN_TMP" ]] || rm -rf -- "$RUN_TMP"
  rmdir -- "$MANIFEST_LOCK"
}
trap cleanup_manifest_run EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
RUN_TMP="$(mktemp -d "${OUT_ROOT}/.geotiff_run.XXXXXX")"
TMP_DIR="$RUN_TMP"
mkdir -p "${TMP_DIR}/manifest_parts"

"${GEOTIFF_PYTHON}" - <<'PY'
import importlib
import os
import shutil

mods = ["numpy", "xarray"]
missing = []
for name in mods:
    try:
        importlib.import_module(name)
    except Exception as exc:
        missing.append(f"{name}: {exc}")

writer_ok = False
writer_errors = []
try:
    importlib.import_module("rasterio")
    writer_ok = True
except Exception as exc:
    writer_errors.append(f"rasterio: {exc}")

try:
    importlib.import_module("osgeo.gdal")
    importlib.import_module("osgeo.osr")
    writer_ok = True
except Exception as exc:
    writer_errors.append(f"osgeo.gdal/osgeo.osr: {exc}")

gdal_translate = os.environ.get("GDAL_TRANSLATE", "gdal_translate")
if shutil.which(gdal_translate) and shutil.which("gdalinfo"):
    writer_ok = True
else:
    writer_errors.append(f"CLI backend requires both {gdal_translate} and gdalinfo")

if not writer_ok:
    missing.append("Need rasterio, GDAL Python bindings, or gdal_translate plus gdalinfo:\n" + "\n".join(writer_errors))

backend_ok = False
for backend in ["netCDF4", "h5netcdf"]:
    try:
        importlib.import_module(backend)
        backend_ok = True
        break
    except Exception:
        pass

if not backend_ok:
    missing.append("Need at least one xarray NetCDF backend: netCDF4 or h5netcdf")

if missing:
    raise SystemExit("Missing Python dependencies for GeoTIFF export:\n" + "\n".join(missing))
PY

process_one_file() (
  set -euo pipefail
  local infile="$1"
  local rel_path rel_dir base outfile manifest_key manifest_part

  rel_path="${infile#${IN_ROOT}/}"
  rel_dir="$(dirname "${rel_path}")"
  base="$(basename "${infile}" .nc)"
  outfile="${OUT_ROOT}/${rel_dir}/${base}.tif"
  manifest_key="$(echo "${rel_path}" | tr '/' '_' | tr -cd '[:alnum:]_.-')"
  manifest_part="$(mktemp "${TMP_DIR}/manifest_parts/part.XXXXXX")"

  echo
  echo "[START] ${rel_path}"

  "${GEOTIFF_PYTHON}" - \
    "${infile}" \
    "${outfile}" \
    "${rel_path}" \
    "${SCALE_FACTORS}" \
    "${DEFAULT_SCALE}" \
    "${ENCODE_DTYPE}" \
    "${COMPRESS}" \
    "${manifest_part}" \
    "${OVERWRITE}" \
    "${FUTURE_UO_UVEL_CM_S_TO_M_S}" \
    "${TMP_DIR}/$(basename "${manifest_part}").encoded.tmp.nc" <<'PY'
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import numpy as np
import xarray as xr

# Atomic publication owns only its lock and private workspace. A pre-existing
# lock is never removed automatically; interrupted writers require inspection.
from contextlib import contextmanager
import os
import shutil
import signal
import tempfile

def file_fingerprint(path):
    stat = os.stat(path)
    return {
        "path": os.path.abspath(path),
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
    }

def provenance_path(final):
    return final + ".provenance.json"

def require_fresh_existing(final, provenance):
    path = provenance_path(final)
    if not os.path.isfile(path):
        raise RuntimeError(f"Existing output lacks provenance sidecar; rerun with OVERWRITE=yes: {final}")
    with open(path) as handle:
        recorded = json.load(handle)
    if recorded != provenance:
        raise RuntimeError(f"Existing output provenance does not match current inputs/settings; rerun with OVERWRITE=yes: {final}")
    print(f"[FRESH] Existing output matches provenance: {final}")

def write_provenance(final, provenance):
    tmp = f"{provenance_path(final)}.tmp.{os.getpid()}"
    with open(tmp, "w") as handle:
        json.dump(provenance, handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(tmp, provenance_path(final))

@contextmanager
def atomic_product(final, overwrite=True, provenance=None):
    os.makedirs(os.path.dirname(final), exist_ok=True)
    lock = final + ".lock"
    try:
        os.mkdir(lock)
    except FileExistsError:
        raise RuntimeError(f"Output locked by another writer (or stale lock): {final}")
    work = None
    previous = signal.getsignal(signal.SIGTERM)
    def interrupted(signum, frame):
        raise SystemExit(128 + signum)
    try:
        signal.signal(signal.SIGTERM, interrupted)
        if os.path.exists(final) and not overwrite:
            if provenance is None:
                raise RuntimeError(f"Existing output cannot be freshness-checked without provenance settings: {final}")
            require_fresh_existing(final, provenance)
            yield None
            return
        work = tempfile.mkdtemp(prefix="." + os.path.basename(final) + ".work.",
                                dir=os.path.dirname(final))
        candidate = os.path.join(work, os.path.basename(final))
        yield candidate
        if not os.path.isfile(candidate) or os.path.getsize(candidate) == 0:
            raise RuntimeError(f"Writer did not create a nonempty candidate: {final}")
        os.replace(candidate, final)
        if provenance is not None:
            write_provenance(final, provenance)
    finally:
        signal.signal(signal.SIGTERM, previous)
        if work is not None:
            shutil.rmtree(work)
        os.rmdir(lock)

def validate_geotiff(path, expected, dtype, nodata, transform, crs, scale, variable):
    # Read every encoded pixel; metadata checks prevent publishing a readable
    # raster with the wrong grid, encoding, or missing-value convention.
    if rasterio is not None:
        with rasterio.open(path) as check:
            if check.count != 1 or check.shape != expected.shape or check.dtypes[0] != dtype or check.nodata != nodata:
                raise ValueError("GeoTIFF shape/dtype/nodata mismatch")
            np.testing.assert_allclose(check.transform.to_gdal(), transform, rtol=0, atol=1e-9)
            if crs and check.crs != rasterio.crs.CRS.from_string(crs):
                raise ValueError("GeoTIFF CRS mismatch")
            metadata = check.tags()
            for row in range(expected.shape[0]):
                np.testing.assert_array_equal(check.read(1, window=((row, row + 1), (0, expected.shape[1])))[0], expected[row])
    elif gdal is not None:
        check = gdal.Open(path)
        if check is None or check.RasterCount != 1:
            raise ValueError("Unreadable GeoTIFF")
        band = check.GetRasterBand(1)
        if (check.RasterYSize, check.RasterXSize) != expected.shape or gdal.GetDataTypeName(band.DataType).lower() != dtype or band.GetNoDataValue() != nodata:
            raise ValueError("GeoTIFF shape/dtype/nodata mismatch")
        np.testing.assert_allclose(check.GetGeoTransform(), transform, rtol=0, atol=1e-9)
        if crs:
            wanted = osr.SpatialReference(); wanted.SetFromUserInput(crs)
            actual = osr.SpatialReference(); actual.ImportFromWkt(check.GetProjection())
            if not actual.IsSame(wanted):
                raise ValueError("GeoTIFF CRS mismatch")
        metadata = check.GetMetadata()
        for row in range(expected.shape[0]):
            np.testing.assert_array_equal(band.ReadAsArray(0, row, expected.shape[1], 1)[0], expected[row])
        band = None; check = None
    else:
        import json
        info = json.loads(subprocess.check_output(["gdalinfo", "-json", path], text=True))
        bands = info.get("bands", [])
        if len(bands) != 1 or tuple(reversed(info["size"])) != expected.shape or bands[0]["type"].lower() != dtype or bands[0].get("noDataValue") != nodata:
            raise ValueError("GeoTIFF shape/dtype/nodata mismatch")
        np.testing.assert_allclose(info["geoTransform"], transform, rtol=0, atol=1e-9)
        if crs == "EPSG:4326" and '4326' not in info.get('coordinateSystem', {}).get('wkt', ''):
            raise ValueError("GeoTIFF CRS mismatch")
        metadata = info.get("metadata", {}).get("", {})
        # ENVI provides a bounded-memory pixel readback using the installed CLI.
        binary = path + ".verify.bin"
        subprocess.run([gdal_translate, '-q', '-of', 'ENVI', path, binary], check=True)
        header = open(binary.rsplit('.', 1)[0] + '.hdr').read()
        order = '>' if re.search(r'byte order\s*=\s*1', header) else '<'
        pixels = np.memmap(binary, dtype=np.dtype(dtype).newbyteorder(order), mode='r', shape=expected.shape)
        for row in range(expected.shape[0]):
            np.testing.assert_array_equal(pixels[row], expected[row])
        del pixels
    if metadata.get("variable") != variable or float(metadata.get("scale_factor", "nan")) != scale or float(metadata.get("offset", "nan")) != 0:
        raise ValueError("GeoTIFF variable/scale/offset metadata mismatch")

try:
    import rasterio
    from rasterio.transform import from_origin
except Exception:
    rasterio = None
    from_origin = None

try:
    from osgeo import gdal, osr
except Exception:
    gdal = None
    osr = None

(
    infile,
    outfile,
    rel_path,
    scale_factors_text,
    default_scale_text,
    encode_dtype,
    compress,
    manifest_part,
    overwrite,
    future_uo_uvel_cm_s_to_m_s,
    tmp_encoded_nc,
) = sys.argv[1:12]

preferred_xy = [
    ("lon", "lat"),
    ("longitude", "latitude"),
    ("x", "y"),
]

ignored_vars = {"o2_fractional_applied", "time_bnds", "climatology_bnds", "lat_bnds", "lon_bnds", "depth_bnds"}

def is_ignored_var(name: str) -> bool:
    lower = name.lower()
    return name in ignored_vars or "bnds" in lower or "bounds" in lower
nodata_by_dtype = {"int16": -32768, "int32": -2147483648}
limits_by_dtype = {
    "int16": (-32767, 32767),
    "int32": (-2147483647, 2147483647),
}
if rasterio is None and gdal is None:
    gdal_translate = os.environ.get("GDAL_TRANSLATE", "gdal_translate")
    if shutil.which(gdal_translate) is None:
        raise SystemExit("Need rasterio, GDAL Python bindings, or command-line gdal_translate for GeoTIFF writing")
else:
    gdal_translate = os.environ.get("GDAL_TRANSLATE", "gdal_translate")

def parse_scale_factors(text):
    values = {}
    for item in text.split(","):
        item = item.strip()
        if not item:
            continue
        if "=" not in item:
            raise SystemExit(f"Bad SCALE_FACTORS item: {item}")
        key, value = item.split("=", 1)
        values[key.strip().lower()] = float(value)
    return values

def choose_main_var(ds):
    data_vars = [v for v in ds.data_vars if not is_ignored_var(v)]
    if not data_vars:
        raise SystemExit(f"No usable data variable found in {infile}")
    for candidate in data_vars:
        if ds[candidate].ndim >= 2:
            return candidate
    return data_vars[0]

def choose_xy(ds, da):
    for x_candidate, y_candidate in preferred_xy:
        if x_candidate in ds and y_candidate in ds:
            return x_candidate, y_candidate
    if "lon" in da.coords and "lat" in da.coords:
        return "lon", "lat"
    raise SystemExit(f"Could not identify x/y coordinates in {infile}")

def axis_spacing(values, name):
    diffs = np.diff(values)
    if diffs.size == 0:
        raise SystemExit(f"{name} coordinate must contain more than one value: {infile}")
    step = float(np.nanmedian(np.abs(diffs)))
    if not np.allclose(np.abs(diffs), step, rtol=1e-4, atol=1e-8):
        raise SystemExit(f"{name} coordinate is not evenly spaced: {infile}")
    return step

def detect_variable_key(path, main_var):
    tokens = [main_var]
    tokens.extend(re.split(r"[/_.-]+", path))
    known = ["thetao", "temp", "so", "salt", "uo", "uvel", "vo", "current_speed", "o2", "chl"]
    for token in tokens:
        low = token.lower()
        if low in known:
            return token
    return main_var

def should_convert_future_uo_uvel_to_m_s(path, main_var, variable_key):
    if future_uo_uvel_cm_s_to_m_s != "yes":
        return False

    parts = path.split("/")
    lower_parts = [part.lower() for part in parts]
    lower_path = path.lower()

    if "future" not in lower_parts or "rcp85" not in lower_parts:
        return False
    if "cesm_f09_g16" not in lower_parts:
        return False
    if "uo" not in lower_parts:
        return False
    return "uvel" in lower_path

scale_factors = parse_scale_factors(scale_factors_text)
default_scale = float(default_scale_text)

with xr.open_dataset(infile) as ds:
    if ("_layer_" in os.path.basename(infile) or "_zone_" in os.path.basename(infile)
            or any(k.startswith("depth_bin_") for k in ds.attrs)):
        raise SystemExit(f"Retired vertical product: {infile}")
    main_var = choose_main_var(ds)
    da = ds[main_var].squeeze(drop=True)

    x_name, y_name = choose_xy(ds, da)
    xcoord = ds[x_name]
    ycoord = ds[y_name]

    if x_name in da.dims and y_name in da.dims:
        da = da.transpose(y_name, x_name)

    if xcoord.ndim != 1 or ycoord.ndim != 1:
        raise SystemExit(
            f"GeoTIFF export requires 1D regular lon/lat or x/y coordinates; "
            f"got {x_name}.ndim={xcoord.ndim}, {y_name}.ndim={ycoord.ndim} in {infile}"
        )

    values = np.asarray(da.values, dtype=np.float64)
    if values.ndim != 2:
        raise SystemExit(f"Expected a 2D variable in {infile}, got ndim={values.ndim}")

    x = np.asarray(xcoord.values, dtype=np.float64)
    y = np.asarray(ycoord.values, dtype=np.float64)
    if values.shape != (y.size, x.size):
        raise SystemExit(
            f"Shape mismatch in {infile}: data={values.shape}, "
            f"{y_name}={y.size}, {x_name}={x.size}"
        )

    x_step = axis_spacing(x, x_name)
    y_step = axis_spacing(y, y_name)

    if x[0] > x[-1]:
        x = x[::-1]
        values = values[:, ::-1]
    if y[0] < y[-1]:
        y = y[::-1]
        values = values[::-1, :]

    west = float(x.min() - x_step / 2.0)
    north = float(y.max() + y_step / 2.0)
    geotransform = (west, x_step, 0.0, north, 0.0, -y_step)
    rasterio_transform = from_origin(west, north, x_step, y_step) if from_origin is not None else None

    variable_key = detect_variable_key(rel_path, main_var)
    scale_factor = scale_factors.get(variable_key.lower(), default_scale)
    if not np.isfinite(scale_factor) or scale_factor <= 0:
        raise SystemExit(f"Scale factor must be positive for {infile}: {scale_factor}")

    units = str(da.attrs.get("units", ""))
    unit_conversion = ""
    if should_convert_future_uo_uvel_to_m_s(rel_path, main_var, variable_key):
        values = values / 100.0
        units = "m s-1"
        unit_conversion = "UVEL cm s-1 converted to uo m s-1 by dividing by 100 before GeoTIFF encoding"

    encoded = np.rint(values * scale_factor)
    valid = np.isfinite(encoded)

    valid_min = float(np.nanmin(values)) if np.isfinite(values).any() else np.nan
    valid_max = float(np.nanmax(values)) if np.isfinite(values).any() else np.nan
    encoded_min = float(np.nanmin(encoded)) if valid.any() else np.nan
    encoded_max = float(np.nanmax(encoded)) if valid.any() else np.nan

    if encode_dtype == "auto":
        lo16, hi16 = limits_by_dtype["int16"]
        dtype_name = "int16"
        if valid.any() and (encoded_min < lo16 or encoded_max > hi16):
            dtype_name = "int32"
    else:
        dtype_name = encode_dtype

    lo, hi = limits_by_dtype[dtype_name]
    if valid.any() and (encoded_min < lo or encoded_max > hi):
        raise SystemExit(
            f"Encoded values exceed {dtype_name} range in {infile}: "
            f"encoded_min={encoded_min}, encoded_max={encoded_max}, "
            f"scale_factor={scale_factor}"
        )

    nodata = nodata_by_dtype[dtype_name]
    out_array = np.full(values.shape, nodata, dtype=np.dtype(dtype_name))
    out_array[valid] = encoded[valid].astype(dtype_name)

    crs = None
    if x_name.lower() in {"lon", "longitude"} and y_name.lower() in {"lat", "latitude"}:
        crs = "EPSG:4326"

    final_outfile = outfile
    provenance = {
        "schema_version": 1,
        "script": "scripts/tools/export_ocean_downscaling_products_to_geotiff.sh",
        "source": file_fingerprint(infile),
        "output": os.path.abspath(final_outfile),
        "settings": {
            "operation": "export_geotiff",
            "rel_path": rel_path,
            "main_var": main_var,
            "variable_key": variable_key,
            "scale_factor": scale_factor,
            "encode_dtype": encode_dtype,
            "encoded_dtype": dtype_name,
            "compress": compress,
            "future_uo_uvel_cm_s_to_m_s": future_uo_uvel_cm_s_to_m_s,
            "unit_conversion": unit_conversion,
            "x_name": x_name,
            "y_name": y_name,
            "crs": crs or "",
        },
    }
    with atomic_product(final_outfile, overwrite == "yes", provenance) as candidate:
        skip_existing = candidate is None
        if candidate is not None:
            outfile = candidate
            if rasterio is not None:
                profile = {
                    "driver": "GTiff",
                    "height": out_array.shape[0],
                    "width": out_array.shape[1],
                    "count": 1,
                    "dtype": dtype_name,
                    "crs": crs,
                    "transform": rasterio_transform,
                    "nodata": nodata,
                    "compress": compress,
                    "predictor": 2,
                    "tiled": True,
                    "blockxsize": 256,
                    "blockysize": 256,
                    "BIGTIFF": "IF_SAFER",
                }
                with rasterio.open(outfile, "w", **profile) as dst:
                    dst.write(out_array, 1)
                    dst.update_tags(
                        variable=main_var,
                        units=units,
                        scale_factor=str(scale_factor),
                        offset="0",
                        decode_formula="real_value = stored_value / scale_factor",
                        source_netcdf=os.path.abspath(infile),
                    )
                    dst.update_tags(
                        1,
                        variable=main_var,
                        units=units,
                        scale_factor=str(scale_factor),
                        offset="0",
                    )
            else:
                if gdal is not None:
                    gdal_dtype_by_name = {
                        "int16": gdal.GDT_Int16,
                        "int32": gdal.GDT_Int32,
                    }
                    driver = gdal.GetDriverByName("GTiff")
                    options = [
                        f"COMPRESS={compress}",
                        "PREDICTOR=2",
                        "TILED=YES",
                        "BLOCKXSIZE=256",
                        "BLOCKYSIZE=256",
                        "BIGTIFF=IF_SAFER",
                    ]
                    dataset = driver.Create(
                        outfile,
                        out_array.shape[1],
                        out_array.shape[0],
                        1,
                        gdal_dtype_by_name[dtype_name],
                        options=options,
                    )
                    if dataset is None:
                        raise SystemExit(f"Could not create GeoTIFF: {outfile}")

                    dataset.SetGeoTransform(geotransform)
                    if crs == "EPSG:4326":
                        srs = osr.SpatialReference()
                        srs.ImportFromEPSG(4326)
                        dataset.SetProjection(srs.ExportToWkt())

                    dataset.SetMetadata(
                        {
                            "variable": main_var,
                            "units": units,
                            "scale_factor": str(scale_factor),
                            "offset": "0",
                            "decode_formula": "real_value = stored_value / scale_factor",
                            "source_netcdf": os.path.abspath(infile),
                        }
                    )
                    band = dataset.GetRasterBand(1)
                    band.SetNoDataValue(nodata)
                    band.SetMetadata({"variable": main_var, "units": units, "scale_factor": str(scale_factor), "offset": "0"})
                    band.WriteArray(out_array)
                    band.FlushCache()
                    dataset.FlushCache()
                    dataset = None
                else:
                    tmp_da = xr.DataArray(
                        out_array,
                        dims=(y_name, x_name),
                        coords={y_name: y, x_name: x},
                        name=main_var,
                        attrs={
                            "units": units,
                            "scale_factor_for_app": scale_factor,
                            "decode_formula": "real_value = stored_value / scale_factor",
                        },
                    )
                    tmp_ds = tmp_da.to_dataset()
                    tmp_ds.attrs["source_netcdf"] = os.path.abspath(infile)
                    tmp_ds.attrs["crs"] = crs or ""
                    encoding = {main_var: {"dtype": dtype_name, "_FillValue": nodata}}
                    os.makedirs(os.path.dirname(tmp_encoded_nc), exist_ok=True)
                    tmp_ds.to_netcdf(tmp_encoded_nc, encoding=encoding)

                    src = f'NETCDF:"{tmp_encoded_nc}":{main_var}'
                    cmd = [
                        gdal_translate,
                        "-of",
                        "GTiff",
                        "-a_nodata",
                        str(nodata),
                        "-mo",
                        f"variable={main_var}",
                        "-mo",
                        f"units={units}",
                        "-mo",
                        f"scale_factor={scale_factor}",
                        "-mo",
                        "offset=0",
                        "-mo",
                        "decode_formula=real_value = stored_value / scale_factor",
                        "-mo",
                        f"source_netcdf={os.path.abspath(infile)}",
                        "-co",
                        f"COMPRESS={compress}",
                        "-co",
                        "PREDICTOR=2",
                        "-co",
                        "TILED=YES",
                        "-co",
                        "BLOCKXSIZE=256",
                        "-co",
                        "BLOCKYSIZE=256",
                        "-co",
                        "BIGTIFF=IF_SAFER",
                        src,
                        outfile,
                    ]
                    if crs == "EPSG:4326":
                        cmd[1:1] = ["-a_srs", "EPSG:4326"]
                    subprocess.run(cmd, check=True)
                    try:
                        os.remove(tmp_encoded_nc)
                    except OSError:
                        pass

            validate_geotiff(candidate, out_array, dtype_name, nodata, geotransform, crs, scale_factor, main_var)
    outfile = final_outfile

    row = {
        "publication_status": "fresh_existing" if skip_existing else "validated_replacement",
        "source_file": os.path.abspath(infile),
        "relative_path": rel_path,
        "geotiff_file": os.path.abspath(outfile),
        "variable": main_var,
        "variable_key": variable_key,
        "units": units,
        "scale_factor": scale_factor,
        "offset": 0,
        "encoded_dtype": dtype_name,
        "nodata": nodata,
        "min_real": valid_min,
        "max_real": valid_max,
        "min_encoded": encoded_min,
        "max_encoded": encoded_max,
        "compress": compress,
        "crs": crs or "",
        "unit_conversion": unit_conversion,
    }

    if skip_existing:
        # A skip does not establish that current settings describe the old TIFF.
        # Retain its previous recorded metadata, or leave unknown fields blank.
        recorded = None
        previous_manifest = os.path.join(os.environ.get("OUT_ROOT", os.path.dirname(outfile)), "geotiff_manifest.csv")
        if os.path.isfile(previous_manifest):
            with open(previous_manifest, newline="") as previous:
                for old_row in csv.DictReader(previous):
                    if old_row.get("relative_path") == rel_path:
                        recorded = old_row
                        break
        row = {key: (recorded or {}).get(key, "") for key in row}
        row.update(relative_path=rel_path, geotiff_file=os.path.abspath(outfile),
                   publication_status="fresh_existing")

    with open(manifest_part, "w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(row.keys()))
        writer.writeheader()
        writer.writerow(row)
PY

  if [[ ! -f "${outfile}" ]]; then
    echo "ERROR: GeoTIFF output was not created: ${outfile}"
    return 1
  fi

  if [[ ! -f "${manifest_part}" ]]; then
    echo "ERROR: GeoTIFF manifest part was not created: ${manifest_part}"
    return 1
  fi

  if [[ -f "${outfile}" && "${OVERWRITE}" == "no" ]]; then
    echo "[KEEP ] Existing ${outfile}; provenance matched and manifest row marked fresh_existing"
  else
    echo "[DONE ] ${outfile}"
  fi
)

echo "============================================================"
echo "Starting NetCDF to integer-scaled GeoTIFF export"
echo "IN ROOT        : ${IN_ROOT}"
echo "OUT ROOT       : ${OUT_ROOT}"
echo "TMP DIR        : ${TMP_DIR}"
echo "GEOTIFF PYTHON : ${GEOTIFF_PYTHON}"
echo "GDAL TRANSLATE : ${GDAL_TRANSLATE}"
echo "SCALE FACTORS  : ${SCALE_FACTORS}"
echo "DEFAULT SCALE  : ${DEFAULT_SCALE}"
echo "ENCODE DTYPE   : ${ENCODE_DTYPE}"
echo "COMPRESS       : ${COMPRESS}"
echo "PARALLEL FILES : ${NPROC}"
echo "OVERWRITE      : ${OVERWRITE}"
echo "FUTURE MODELS  : ${FUTURE_MODELS}"
echo "EXCLUDE FUTURE : ${EXCLUDE_FUTURE_MODELS:-<none>}"
echo "RESOLUTIONS    : ${RESOLUTIONS}"
echo "FILE FILTER    : ${FILE_INCLUDE_REGEX:-<none>}"
echo "============================================================"

mapfile -t files < <(
  while IFS= read -r file; do
    rel_file="${file#${IN_ROOT}/}"
    include_relative_path "${rel_file}" && include_resolution_path "${rel_file}" && printf '%s\n' "${file}"
  done < <(find "${IN_ROOT}" -type f -name "*.nc" | sort)
)
if [[ -n "${FILE_INCLUDE_REGEX}" ]]; then
  filtered_files=()
  for file in "${files[@]}"; do
    rel_file="${file#${IN_ROOT}/}"
    if [[ "${rel_file}" =~ ${FILE_INCLUDE_REGEX} ]]; then
      filtered_files+=("${file}")
    fi
  done
  files=("${filtered_files[@]}")
fi
if (( ${#files[@]} == 0 )); then
  echo "ERROR: No NetCDF files found under: ${IN_ROOT}"
  if [[ -n "${FILE_INCLUDE_REGEX}" ]]; then
    echo "ERROR: FILE_INCLUDE_REGEX matched no files: ${FILE_INCLUDE_REGEX}"
  fi
  exit 1
fi

"${GEOTIFF_PYTHON}" - "${files[0]}" <<'PY'
import sys
import xarray as xr

infile = sys.argv[1]
try:
    with xr.open_dataset(infile):
        pass
except Exception as exc:
    raise SystemExit(
        "GeoTIFF export preflight failed before processing files.\n"
        f"Could not open NetCDF input with the configured Python environment: {infile}\n"
        f"Reason: {exc}"
    )
PY

export FUTURE_UO_UVEL_CM_S_TO_M_S
export IN_ROOT OUT_ROOT TMP_DIR GEOTIFF_PYTHON GDAL_TRANSLATE SCALE_FACTORS DEFAULT_SCALE ENCODE_DTYPE COMPRESS OVERWRITE RESOLUTIONS
export -f process_one_file

set +e
printf '%s\0' "${files[@]}" \
  | xargs -0 -n 1 -P "${NPROC}" bash -c 'process_one_file "$1"' _
xargs_status=$?
set -e

mapfile -t manifest_parts < <(find "${TMP_DIR}/manifest_parts" -type f -name "part.*" | sort)
if (( xargs_status != 0 )); then
  echo "ERROR: GeoTIFF workers failed; the existing manifest is retained." >&2
  exit "$xargs_status"
fi
if (( ${#manifest_parts[@]} != ${#files[@]} )); then
  echo "ERROR: Missing GeoTIFF manifest rows; existing manifest retained." >&2
  exit 1
fi

manifest="${OUT_ROOT}/geotiff_manifest.csv"
new_manifest="${TMP_DIR}/geotiff_manifest.new.$$.csv"
first_part="${manifest_parts[0]:-}"
if [[ -z "${first_part}" ]]; then
  echo "ERROR: No manifest parts were created"
  exit 1
fi

head -n 1 "${first_part}" > "${new_manifest}"
for part in "${manifest_parts[@]}"; do
  tail -n +2 "${part}" >> "${new_manifest}"
done

"${GEOTIFF_PYTHON}" - "$new_manifest" <<'PY_VALIDATE_MANIFEST'
import csv
import os
import sys
with open(sys.argv[1], newline="") as handle:
    rows = list(csv.DictReader(handle))
keys = [row["relative_path"] for row in rows]
if not rows or len(keys) != len(set(keys)):
    raise SystemExit("ERROR: Empty or duplicate manifest rows")
if any(not os.path.isfile(row["geotiff_file"]) for row in rows):
    raise SystemExit("ERROR: Manifest references missing GeoTIFF")
PY_VALIDATE_MANIFEST

if [[ -n "${FILE_INCLUDE_REGEX}" && -f "${manifest}" ]]; then
  echo "Merging filtered manifest refresh into existing manifest: ${manifest}"
  "${GEOTIFF_PYTHON}" - "${manifest}" "${new_manifest}" "${manifest}" <<'PY'
import csv
import os
import sys
import tempfile

old_manifest, refreshed_manifest, out_manifest = sys.argv[1:4]
key_field = "relative_path"

def read_rows(path):
    with open(path, newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader), list(reader.fieldnames or [])

old_rows, old_fields = read_rows(old_manifest)
new_rows, new_fields = read_rows(refreshed_manifest)

fields = []
for field_list in (old_fields, new_fields):
    for field in field_list:
        if field not in fields:
            fields.append(field)

merged = {}
order = []
for row in old_rows:
    key = row.get(key_field)
    if not key:
        key = row.get("geotiff_file", "")
    if key not in merged:
        order.append(key)
    merged[key] = row

for row in new_rows:
    key = row.get(key_field)
    if not key:
        key = row.get("geotiff_file", "")
    if key not in merged:
        order.append(key)
    merged[key] = row

out_dir = os.path.dirname(out_manifest)
fd, tmp_path = tempfile.mkstemp(prefix=".geotiff_manifest.", suffix=".csv", dir=out_dir)
os.close(fd)
try:
    with open(tmp_path, "w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for key in order:
            writer.writerow(merged[key])
    os.replace(tmp_path, out_manifest)
finally:
    try:
        os.remove(tmp_path)
    except FileNotFoundError:
        pass

print(f"old_rows={len(old_rows)} refreshed_rows={len(new_rows)} merged_rows={len(order)}")
PY
else
  mv -f "${new_manifest}" "${manifest}"
fi

echo
echo "Manifest written: ${manifest}"
echo "All NetCDF to integer-scaled GeoTIFF exports completed."
