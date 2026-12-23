#!/usr/bin/env bash
# ==============================================================================
#  Curated ocean downscaling by-depth NetCDF to CSV exporter
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Read curated by-depth NetCDF products from:
#        /home/SB5/ocean_downscaling_products_bydepth
#    - Mirror the same structure into:
#        /home/SB5/ocean_downscaling_products_bydepth_txt
#    - Export each 2D NetCDF file to a plain CSV table
#    - Write CSV columns as:
#        x,y,depth,<variable>_<units>
#
#  Intended to be run on Slurm-based HPC systems.
# ==============================================================================

#SBATCH -p grit_nodes
#SBATCH --job-name=bydepth_csv
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=6
#SBATCH --mem=128G
#SBATCH -t 1-00:00:00
#SBATCH --mail-type=END,FAIL
#SBATCH --mail-user=ibrito@ucsb.edu
#SBATCH --output=/home/sandbox-sparc/cesmle-ocn-fetch/logs/bydepth_csv_%j.out
#SBATCH --error=/home/sandbox-sparc/cesmle-ocn-fetch/logs/bydepth_csv_%j.err
#SBATCH --chdir=/home/sandbox-sparc/cesmle-ocn-fetch

set -euo pipefail
shopt -s nullglob

# ==============================================================================
# Optional env vars
#   IN_ROOT          : by-depth NetCDF root
#                      (default: /home/SB5/ocean_downscaling_products_bydepth)
#   OUT_ROOT         : mirrored CSV root
#                      (default: /home/SB5/ocean_downscaling_products_bydepth_txt)
#   TMP_DIR          : temp / bookkeeping directory
#                      (default: <OUT_ROOT>/tmp_export_csv)
#   DROP_MISSING     : yes | no
#                      yes -> drop rows where data value is missing
#                      no  -> keep rows with empty CSV values
#                      (default: yes)
#   FUTURE_MODELS    : auto or space-separated future top-level branches to include
#                      including IN_ROOT inside a future/model subtree
#                      (default: auto)
#   EXCLUDE_FUTURE_MODELS
#                    : space-separated future top-level branches to exclude
#                      including IN_ROOT inside a future/model subtree
#                      (default: cesm_f09_g16 legacy_downscaled_rcp85; empty clears)
# ==============================================================================
IN_ROOT="${IN_ROOT:-/home/SB5/ocean_downscaling_products_bydepth}"
OUT_ROOT="${OUT_ROOT:-/home/SB5/ocean_downscaling_products_bydepth_txt}"
for root in "$IN_ROOT" "$OUT_ROOT"; do
  if [[ "$root" =~ /ocean_downscaling_products_(layers|pelagic) ]]; then
    echo "ERROR: Retired vertical product tree: $root" >&2
    exit 1
  fi
done
TMP_DIR="${TMP_DIR:-${OUT_ROOT}/tmp_export_csv}"
DROP_MISSING="${DROP_MISSING:-yes}"
FUTURE_MODELS="${FUTURE_MODELS:-auto}"
# Production selection: omit retired branches; retain discovery of new models.
EXCLUDE_FUTURE_MODELS="${EXCLUDE_FUTURE_MODELS-cesm_f09_g16 legacy_downscaled_rcp85}"
NPROC="${SLURM_CPUS_PER_TASK:-6}"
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

if [[ ! -d "${IN_ROOT}" ]]; then
  echo "ERROR: IN_ROOT does not exist: ${IN_ROOT}"
  exit 1
fi
# Resolve a relative input root once, including direct subtree invocations.
MODEL_SELECTION_ROOT="$(cd "${IN_ROOT}" && pwd -P)"

if [[ "${DROP_MISSING}" != "yes" && "${DROP_MISSING}" != "no" ]]; then
  echo "ERROR: DROP_MISSING must be yes or no"
  exit 1
fi

mkdir -p "${OUT_ROOT}" "${TMP_DIR}"

process_one_file() (
  set -euo pipefail
  local infile="$1"
  local rel_path rel_dir base outfile

  rel_path="${infile#${IN_ROOT}/}"
  rel_dir="$(dirname "${rel_path}")"
  base="$(basename "${infile}" .nc)"
  outfile="${OUT_ROOT}/${rel_dir}/${base}.csv"

  mkdir -p "$(dirname "${outfile}")"

  echo
  echo "[START] ${rel_path}"

  python3 - "${infile}" "${outfile}" "${DROP_MISSING}" <<'PY'
import sys
import re
import json
import numpy as np
import pandas as pd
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

infile, outfile, drop_missing_flag = sys.argv[1], sys.argv[2], sys.argv[3]
drop_missing = drop_missing_flag == "yes"

preferred_xy = [
    ("lon", "lat"),
    ("longitude", "latitude"),
    ("x", "y"),
]

ignored_vars = {"time_bnds", "lat_bnds", "lon_bnds", "depth_bnds"}

def sanitize_units(units: str) -> str:
    text = (units or "").strip()
    if not text:
        return "unitless"
    text = text.replace(" ", "")
    text = text.replace("/", "per")
    text = re.sub(r"[^A-Za-z0-9+-]", "", text)
    return text or "unitless"

def depth_from_filename(path: str):
    match = re.search(r"_depth_(\d+)p(\d+)m\.nc$", path)
    if not match:
        return np.nan
    return float(f"{int(match.group(1))}.{match.group(2)}")

with xr.open_dataset(infile) as ds:
    if ("_layer_" in os.path.basename(infile) or "_zone_" in os.path.basename(infile)
            or any(k.startswith("depth_bin_") for k in ds.attrs)):
        raise SystemExit(f"Retired vertical product: {infile}")
    data_vars = [v for v in ds.data_vars if v not in ignored_vars]
    if not data_vars:
        raise SystemExit(f"No usable data variable found in {infile}")

    main_var = None
    for candidate in data_vars:
        if ds[candidate].ndim >= 2:
            main_var = candidate
            break

    if main_var is None:
        main_var = data_vars[0]

    da = ds[main_var]
    # By-depth files can still carry singleton dimensions such as time=1.
    # Collapse those before checking for the final horizontal field.
    da = da.squeeze(drop=True)

    x_name = None
    y_name = None
    for x_candidate, y_candidate in preferred_xy:
        if x_candidate in ds and y_candidate in ds:
            x_name = x_candidate
            y_name = y_candidate
            break

    if x_name is None or y_name is None:
        if "lon" in da.coords and "lat" in da.coords:
            x_name, y_name = "lon", "lat"
        else:
            raise SystemExit(f"Could not identify x/y coordinates in {infile}")

    xcoord = ds[x_name]
    ycoord = ds[y_name]

    if xcoord.ndim == 1 and ycoord.ndim == 1:
        xx, yy = np.meshgrid(xcoord.values, ycoord.values)
    elif xcoord.ndim == 2 and ycoord.ndim == 2:
        xx, yy = xcoord.values, ycoord.values
    else:
        raise SystemExit(f"Unsupported coordinate dimensionality in {infile}")

    depth_value = np.nan
    for depth_name in ["depth", "depth_below_sea", "lev", "z_t"]:
        if depth_name in ds.coords:
            depth_da = ds[depth_name].squeeze(drop=True)
            if depth_da.ndim == 0:
                depth_value = float(depth_da.values)
                break
        elif depth_name in ds:
            depth_da = ds[depth_name].squeeze(drop=True)
            if depth_da.ndim == 0:
                depth_value = float(depth_da.values)
                break

    if np.isnan(depth_value):
        depth_value = depth_from_filename(infile)

    values = da.values
    if values.ndim != 2:
        raise SystemExit(f"Expected a 2D variable in {infile}, got ndim={values.ndim}")

    if values.shape != xx.shape or values.shape != yy.shape:
        raise SystemExit(
            f"Shape mismatch in {infile}: data={values.shape}, x={xx.shape}, y={yy.shape}"
        )

    units = sanitize_units(str(da.attrs.get("units", "")))
    value_column = f"{main_var}_{units}"

    df = pd.DataFrame(
        {
            "x": xx.ravel(),
            "y": yy.ravel(),
            "depth": np.full(xx.size, depth_value),
            value_column: values.ravel(),
        }
    )

    if drop_missing:
        df = df[df[value_column].notna()]

    provenance = {
        "schema_version": 1,
        "script": "scripts/tools/export_ocean_downscaling_products_bydepth_to_csv.sh",
        "source": file_fingerprint(infile),
        "output": os.path.abspath(outfile),
        "settings": {
            "operation": "export_csv",
            "drop_missing": drop_missing_flag,
            "main_var": main_var,
            "value_column": value_column,
        },
    }
    with atomic_product(outfile, provenance=provenance) as candidate:
        df.to_csv(candidate, index=False)
        check = pd.read_csv(candidate, float_precision="round_trip")
        pd.testing.assert_frame_equal(check, df.reset_index(drop=True),
                                      check_dtype=False, check_exact=False, rtol=1e-12, atol=1e-12)
PY

  echo "[DONE ] ${outfile}"
)

echo "============================================================"
echo "Starting by-depth NetCDF to CSV export"
echo "IN ROOT         : ${IN_ROOT}"
echo "OUT ROOT        : ${OUT_ROOT}"
echo "TMP DIR         : ${TMP_DIR}"
echo "DROP MISSING    : ${DROP_MISSING}"
echo "FUTURE MODELS   : ${FUTURE_MODELS}"
echo "EXCLUDE FUTURE  : ${EXCLUDE_FUTURE_MODELS:-<none>}"
echo "PARALLEL FILES  : ${NPROC}"
echo "============================================================"

mapfile -t files < <(
  while IFS= read -r file; do
    rel_path="${file#${IN_ROOT}/}"
    include_relative_path "${rel_path}" && printf '%s\n' "${file}"
  done < <(find "${IN_ROOT}" -type f -name "*.nc" | sort)
)
if (( ${#files[@]} == 0 )); then
  echo "ERROR: No NetCDF files found under: ${IN_ROOT}"
  exit 1
fi

for infile in "${files[@]}"; do
  :
done

export IN_ROOT OUT_ROOT TMP_DIR DROP_MISSING FUTURE_MODELS EXCLUDE_FUTURE_MODELS
export -f process_one_file

printf '%s\0' "${files[@]}" \
  | xargs -0 -n 1 -P "${NPROC}" bash -c 'process_one_file "$1"' _

echo
echo "All by-depth CSV exports completed."
