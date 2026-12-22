#!/usr/bin/env bash
# ==============================================================================
#  Baseline + anomaly adder with coastal gap fill on the target baseline grid
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Read one baseline climatology file and one anomaly/delta file
#    - Optionally remap the anomaly to the baseline target grid
#    - Fill coastal anomaly gaps on the trusted baseline wet mask
#    - Add the filled anomaly to the baseline
#    - Dynamically fill missing top layers in the final output
#    - Write the native target-grid output
#    - Optionally regrid the final downscaled output to a second grid
#
#  Intended to be run on Slurm-based HPC systems.
# ==============================================================================

#SBATCH -p grit_nodes
#SBATCH --job-name=add_anom_cf
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=256G
#SBATCH -t 5-00:00:00
#SBATCH --mail-type=END,FAIL
#SBATCH --mail-user=ibrito@ucsb.edu
#SBATCH --output=/home/sandbox-sparc/cesmle-ocn-fetch/logs/add_anom_cf_%j.out
#SBATCH --error=/home/sandbox-sparc/cesmle-ocn-fetch/logs/add_anom_cf_%j.err
#SBATCH --chdir=/home/sandbox-sparc/cesmle-ocn-fetch

set -euo pipefail
export OMP_NUM_THREADS=1

# ==============================================================================
# Required env vars
#   DATASET_LABEL             : label for logs and default names
#   VAR                       : variable label for logs
#   BASELINE_FILE             : baseline climatology file on the trusted target grid
#   ANOMALY_FILE              : anomaly/delta file
#   OUT_DIR                   : directory for native downscaled output
#
# Optional env vars
#   TMP_DIR                   : temp directory (default: <OUT_DIR>/tmp_add)
#   OUT_PREFIX                : output prefix (default: <DATASET_LABEL>_<VAR>)
#   FUTURE_TAG                : future window tag (default: future)
#   OUT_SUFFIX                : native output suffix (default: downscaled)
#   NATIVE_SUFFIX             : optional suffix appended to native output names,
#                               e.g. grid_0p05_global
#   ANOMALY_MODE              : additive | log_ratio (default: additive)
#   WRITE_NATIVE_OUTPUT       : yes | no (default: yes)
#   FILL_TOP_MISSING          : yes | no (default: yes)
#   FILL_TOP_MISSING_ANOMALY  : yes | no, fill missing shallow anomaly levels
#                               from the first deeper finite anomaly before
#                               adding to baseline. This prevents a fully
#                               missing top anomaly layer from becoming a zero
#                               anomaly through the complete-fill fallback
#                               (default: no)
#   WRITE_FILLED_ANOM         : yes | no (default: no)
#   FILLED_ANOM_DIR           : output dir for debug filled anomalies
#   REGRID_OUTPUT             : yes | no (default: no)
#   REGRID_METHOD             : CDO method for output regrid (default: remapdis)
#   REGRID_GRIDFILE           : target grid file when REGRID_OUTPUT=yes
#   REGRID_OUT_DIR            : output dir for regridded products
#   REGRID_SUFFIX             : suffix for regridded products
#   REMAP_ANOMALY_TO_BASELINE : yes | no (default: no)
#   ANOMALY_GRIDFILE          : target grid file used to remap anomaly onto the
#                               baseline grid when REMAP_ANOMALY_TO_BASELINE=yes
#   ANOMALY_REGRID_METHOD     : auto | CDO method for anomaly remap (default: auto)
#   ANOMALY_AUTO_METHOD_DEFAULT
#                             : remap op for regular lon/lat anomaly sources
#                               (default: remapbil)
#   ANOMALY_AUTO_METHOD_CURVILINEAR
#                             : remap op for curvilinear/unstructured anomaly
#                               sources (default: remapdis)
#   COASTAL_FILL              : yes | no (default: yes)
#   COASTAL_FILL_METHOD       : nearest | distance_weighted
#                               (default: distance_weighted)
#   COASTAL_MASK_FILE         : optional file defining wet mask/fill domain.
#                               If unset, baseline finite cells define the mask.
#   COASTAL_MASK_VAR          : optional variable name in COASTAL_MASK_FILE.
#                               If unset, first non-bounds variable is used.
#   FILL_BASELINE_COASTAL_GAPS
#                             : yes | no, fill missing baseline cells inside
#                               the coastal mask before adding anomaly
#                               (default: no)
#   COASTAL_FILL_MAX_STEPS    : maximum neighbor-expansion steps for coastal fill
#                               on the trusted baseline wet mask (default: 12)
#   COASTAL_FILL_WEIGHT_POWER : inverse-distance weighting exponent used when
#                               COASTAL_FILL_METHOD=distance_weighted
#                               (default: 2.0)
#   COASTAL_FILL_MIN_DONORS   : target minimum donor count for
#                               COASTAL_FILL_METHOD=distance_weighted
#                               (default: 4)
#   COASTAL_FILL_REQUIRE_COMPLETE
#                             : yes | no, after the bounded donor search, keep
#                               filling remaining missing anomaly cells inside
#                               the wet mask by local propagation until the mask
#                               is complete or no donors exist (default: no)
#   COASTAL_FILL_COMPLETE_FALLBACK_VALUE
#                             : numeric value assigned to any wet-mask anomaly
#                               cells still missing after force-complete local
#                               propagation. A value of 0 means unchanged
#                               baseline for additive anomalies and unchanged
#                               multiplicative factor for log-ratio anomalies
#                               (default: 0). Oxygen always leaves unsupported
#                               changes missing for ensemble calculations.
#   OUTPUT_BOUNDS_SPEC        : optional space-separated bounds by output var.
#                               Format: var:min:max. Leave min or max empty for
#                               one-sided bounds, e.g. mlotst:0: siconc:0:1
#   ANOMALY_SCALE_SPEC        : optional space-separated anomaly scale factors
#                               by output var. Format: var:scale, e.g.
#                               siconc:0.01 to convert percent-point anomalies
#                               before adding to a fraction baseline.
#   OUTPUT_TIME_START         : optional output climatology-window start date
#   OUTPUT_TIME_END           : optional output climatology-window end date
# ==============================================================================
DATASET_LABEL="${DATASET_LABEL:-dataset}"
VAR="${VAR:-}"
if [[ "$VAR" == o2 ]]; then
  # SLURM may execute a spooled copy of the worker from the repository root.
  oxygen_dir="$(dirname "${BASH_SOURCE[0]}")"
  [[ -f "$oxygen_dir/oxygen_transfer.py" ]] || oxygen_dir="$PWD/scripts/core"
  export PYTHONPATH="$oxygen_dir${PYTHONPATH:+:$PYTHONPATH}"
fi
BASELINE_FILE="${BASELINE_FILE:-}"
ANOMALY_FILE="${ANOMALY_FILE:-}"
OUT_DIR="${OUT_DIR:-}"

TMP_DIR="${TMP_DIR:-}"
OUT_PREFIX="${OUT_PREFIX:-}"
FUTURE_TAG="${FUTURE_TAG:-future}"
OUT_SUFFIX="${OUT_SUFFIX:-downscaled}"
NATIVE_SUFFIX="${NATIVE_SUFFIX:-}"
ANOMALY_MODE="${ANOMALY_MODE:-additive}"
WRITE_NATIVE_OUTPUT="${WRITE_NATIVE_OUTPUT:-yes}"
FILL_TOP_MISSING="${FILL_TOP_MISSING:-yes}"
FILL_TOP_MISSING_ANOMALY="${FILL_TOP_MISSING_ANOMALY:-no}"
WRITE_FILLED_ANOM="${WRITE_FILLED_ANOM:-no}"
FILLED_ANOM_DIR="${FILLED_ANOM_DIR:-}"
REGRID_OUTPUT="${REGRID_OUTPUT:-no}"
REGRID_METHOD="${REGRID_METHOD:-remapdis}"
REGRID_GRIDFILE="${REGRID_GRIDFILE:-}"
REGRID_OUT_DIR="${REGRID_OUT_DIR:-}"
REGRID_SUFFIX="${REGRID_SUFFIX:-}"
OUTPUT_TIME_START="${OUTPUT_TIME_START:-}"
OUTPUT_TIME_END="${OUTPUT_TIME_END:-}"
CLIMATOLOGY_MODE="${CLIMATOLOGY_MODE:-whole}"
ADD_SCRATCH_ROOT="${ADD_SCRATCH_ROOT:-}"
ADD_MONTH="${ADD_MONTH:-}"
ADD_SEASON="${ADD_SEASON:-}"
BASELINE_TAG="${BASELINE_TAG:-2006-2014}"
if [[ "$CLIMATOLOGY_MODE" != whole && "$CLIMATOLOGY_MODE" != monthly && "$CLIMATOLOGY_MODE" != seasonal ]]; then
  echo "ERROR: CLIMATOLOGY_MODE must be whole, monthly or seasonal" >&2
  exit 1
fi

REMAP_ANOMALY_TO_BASELINE="${REMAP_ANOMALY_TO_BASELINE:-no}"
ANOMALY_GRIDFILE="${ANOMALY_GRIDFILE:-}"
ANOMALY_REGRID_METHOD="${ANOMALY_REGRID_METHOD:-auto}"
ANOMALY_AUTO_METHOD_DEFAULT="${ANOMALY_AUTO_METHOD_DEFAULT:-remapbil}"
ANOMALY_AUTO_METHOD_CURVILINEAR="${ANOMALY_AUTO_METHOD_CURVILINEAR:-remapdis}"
COASTAL_FILL="${COASTAL_FILL:-yes}"
COASTAL_FILL_METHOD="${COASTAL_FILL_METHOD:-distance_weighted}"
COASTAL_MASK_FILE="${COASTAL_MASK_FILE:-}"
COASTAL_MASK_VAR="${COASTAL_MASK_VAR:-}"
FILL_BASELINE_COASTAL_GAPS="${FILL_BASELINE_COASTAL_GAPS:-no}"
COASTAL_FILL_MAX_STEPS="${COASTAL_FILL_MAX_STEPS:-12}"
COASTAL_FILL_WEIGHT_POWER="${COASTAL_FILL_WEIGHT_POWER:-2.0}"
COASTAL_FILL_MIN_DONORS="${COASTAL_FILL_MIN_DONORS:-4}"
COASTAL_FILL_REQUIRE_COMPLETE="${COASTAL_FILL_REQUIRE_COMPLETE:-no}"
COASTAL_FILL_COMPLETE_FALLBACK_VALUE="${COASTAL_FILL_COMPLETE_FALLBACK_VALUE:-0}"
OUTPUT_BOUNDS_SPEC="${OUTPUT_BOUNDS_SPEC:-}"
ANOMALY_SCALE_SPEC="${ANOMALY_SCALE_SPEC:-}"

if [[ -z "$VAR" || -z "$BASELINE_FILE" || -z "$ANOMALY_FILE" || -z "$OUT_DIR" ]]; then
  echo "ERROR: Missing required environment variables."
  echo "Required: VAR, BASELINE_FILE, ANOMALY_FILE, OUT_DIR"
  exit 1
fi

if [[ "$CLIMATOLOGY_MODE" == whole && ! -f "$BASELINE_FILE" ]]; then
  echo "ERROR: Baseline file not found: ${BASELINE_FILE}"
  exit 1
fi

if [[ "$CLIMATOLOGY_MODE" == whole && ! -f "$ANOMALY_FILE" ]]; then
  echo "ERROR: Anomaly file not found: ${ANOMALY_FILE}"
  exit 1
fi

for flag_var in WRITE_NATIVE_OUTPUT FILL_TOP_MISSING FILL_TOP_MISSING_ANOMALY WRITE_FILLED_ANOM REGRID_OUTPUT REMAP_ANOMALY_TO_BASELINE COASTAL_FILL FILL_BASELINE_COASTAL_GAPS COASTAL_FILL_REQUIRE_COMPLETE; do
  flag_val="${!flag_var}"
  if [[ "$flag_val" != "yes" && "$flag_val" != "no" ]]; then
    echo "ERROR: ${flag_var} must be yes or no"
    exit 1
  fi
done

if [[ "${COASTAL_FILL_METHOD}" != "nearest" && "${COASTAL_FILL_METHOD}" != "distance_weighted" ]]; then
  echo "ERROR: COASTAL_FILL_METHOD must be nearest or distance_weighted"
  exit 1
fi

if [[ "${ANOMALY_MODE}" != "additive" && "${ANOMALY_MODE}" != "log_ratio" ]]; then
  echo "ERROR: ANOMALY_MODE must be one of: additive, log_ratio"
  exit 1
fi

if [[ "$REMAP_ANOMALY_TO_BASELINE" == "yes" && ! -f "$ANOMALY_GRIDFILE" ]]; then
  echo "ERROR: ANOMALY_GRIDFILE must exist when REMAP_ANOMALY_TO_BASELINE=yes"
  exit 1
fi

if [[ "$CLIMATOLOGY_MODE" == whole && -n "$COASTAL_MASK_FILE" && ! -f "$COASTAL_MASK_FILE" ]]; then
  echo "ERROR: COASTAL_MASK_FILE does not exist: ${COASTAL_MASK_FILE}"
  exit 1
fi

if [[ "$REGRID_OUTPUT" == "yes" && ! -f "$REGRID_GRIDFILE" ]]; then
  echo "ERROR: REGRID_GRIDFILE must exist when REGRID_OUTPUT=yes"
  exit 1
fi

if [[ -z "$TMP_DIR" ]]; then
  TMP_DIR="${OUT_DIR}/tmp_add"
fi

if [[ -z "$OUT_PREFIX" ]]; then
  OUT_PREFIX="${DATASET_LABEL}_${VAR}"
fi

if [[ "$WRITE_FILLED_ANOM" == "yes" && -z "$FILLED_ANOM_DIR" ]]; then
  FILLED_ANOM_DIR="${OUT_DIR}/filled_anomaly"
fi

if [[ "$REGRID_OUTPUT" == "yes" ]]; then
  if [[ -z "$REGRID_OUT_DIR" ]]; then
    REGRID_OUT_DIR="${OUT_DIR}/regridded"
  fi
  if [[ -z "$REGRID_SUFFIX" ]]; then
    REGRID_SUFFIX="$(basename "$REGRID_GRIDFILE" .txt)"
  fi
fi

if [[ "$CLIMATOLOGY_MODE" != whole || -n "$ADD_SCRATCH_ROOT" ]]; then
  if [[ -z "$ADD_SCRATCH_ROOT" || "$WRITE_NATIVE_OUTPUT" != yes || "$WRITE_FILLED_ANOM" != no ]]; then
    echo "ERROR: Scratch downscaling requires ADD_SCRATCH_ROOT, WRITE_NATIVE_OUTPUT=yes and WRITE_FILLED_ANOM=no" >&2
    exit 1
  fi
  pair_helper="$(dirname "${BASH_SOURCE[0]}")/delta_from_climatologies.slurm.sh"
  if [[ ! -f "$pair_helper" ]]; then
    pair_helper="${PWD}/scripts/core/delta_from_climatologies.slurm.sh"
  fi
  source "$pair_helper"
  export VAR BASELINE_FILE ANOMALY_FILE OUT_DIR TMP_DIR OUT_PREFIX FUTURE_TAG BASELINE_TAG
  export CLIMATOLOGY_MODE ADD_SCRATCH_ROOT ANOMALY_MODE WRITE_NATIVE_OUTPUT WRITE_FILLED_ANOM
  export FILL_TOP_MISSING FILL_TOP_MISSING_ANOMALY OUT_SUFFIX NATIVE_SUFFIX DATASET_LABEL
  export REGRID_OUTPUT REGRID_METHOD REGRID_GRIDFILE REGRID_OUT_DIR REGRID_SUFFIX
  export REMAP_ANOMALY_TO_BASELINE ANOMALY_GRIDFILE ANOMALY_REGRID_METHOD
  export ANOMALY_AUTO_METHOD_DEFAULT ANOMALY_AUTO_METHOD_CURVILINEAR
  export COASTAL_FILL COASTAL_FILL_METHOD COASTAL_MASK_FILE COASTAL_MASK_VAR FILL_BASELINE_COASTAL_GAPS
  export COASTAL_FILL_MAX_STEPS COASTAL_FILL_WEIGHT_POWER COASTAL_FILL_MIN_DONORS
  export COASTAL_FILL_REQUIRE_COMPLETE COASTAL_FILL_COMPLETE_FALLBACK_VALUE OUTPUT_BOUNDS_SPEC ANOMALY_SCALE_SPEC
  climatology_pair_batch "$0" addition
  exit "$?"
fi

mkdir -p "${OUT_DIR}" "${TMP_DIR}"
if [[ "$WRITE_FILLED_ANOM" == "yes" ]]; then
  mkdir -p "${FILLED_ANOM_DIR}"
fi
if [[ "$REGRID_OUTPUT" == "yes" ]]; then
  mkdir -p "${REGRID_OUT_DIR}"
fi

NATIVE_NAME="${OUT_PREFIX}_${OUT_SUFFIX}_${FUTURE_TAG}"
if [[ -n "${NATIVE_SUFFIX}" ]]; then
  NATIVE_NAME="${NATIVE_NAME}_${NATIVE_SUFFIX}"
fi

NATIVE_FILE="${OUT_DIR}/${NATIVE_NAME}.nc"
TMP_NATIVE="${TMP_DIR}/${NATIVE_NAME}.tmp.nc"
TMP_ANOM_TARGET="${TMP_DIR}/${OUT_PREFIX}_anomaly_on_target_${FUTURE_TAG}.tmp.nc"
QC_MASK_NAME="${VAR}_log_ratio_qc_valid"

if [[ "$WRITE_FILLED_ANOM" == "yes" ]]; then
  FILLED_ANOM_FILE="${FILLED_ANOM_DIR}/${OUT_PREFIX}_filled_anomaly_${FUTURE_TAG}.nc"
else
  FILLED_ANOM_FILE=""
fi

if [[ "$REGRID_OUTPUT" == "yes" ]]; then
  REGRID_FILE="${REGRID_OUT_DIR}/${OUT_PREFIX}_${OUT_SUFFIX}_${FUTURE_TAG}_${REGRID_SUFFIX}.nc"
  TMP_REGRID="${TMP_DIR}/${OUT_PREFIX}_${OUT_SUFFIX}_${FUTURE_TAG}_${REGRID_SUFFIX}.tmp.nc"
fi

detect_gridtype() {
  local src="$1"
  local gridtype

  gridtype="$(cdo -s griddes "$src" 2>/dev/null | awk '$1 == "gridtype" {print $3; exit}')"
  if [[ -z "$gridtype" ]]; then
    gridtype="unknown"
  fi
  printf '%s\n' "$gridtype"
}

resolve_anomaly_method() {
  local src="$1"
  local gridtype

  if [[ "$ANOMALY_REGRID_METHOD" != "auto" ]]; then
    printf '%s\n' "$ANOMALY_REGRID_METHOD"
    return 0
  fi

  gridtype="$(detect_gridtype "$src")"
  case "$gridtype" in
    curvilinear|unstructured)
      printf '%s\n' "$ANOMALY_AUTO_METHOD_CURVILINEAR"
      ;;
    *)
      printf '%s\n' "$ANOMALY_AUTO_METHOD_DEFAULT"
      ;;
  esac
}

remap_preserving_qc_mask() {
  local src="$1"
  local dst="$2"
  local method="$3"
  local gridfile="$4"
  local prefix="$5"
  local fields="$VAR"
  if [[ "$VAR" == o2 ]]; then fields="o2,$6"; fi
  local data_tmp="${prefix}.data.nc"
  local mask_tmp="${prefix}.mask.nc"
  local masked_tmp="${prefix}.masked.nc"
  local output_args=()
  if [[ -n "$ADD_MONTH$ADD_SEASON" ]]; then
    output_args=(-f nc4c -z zip_1)
  fi

  rm -f "${data_tmp}" "${mask_tmp}" "${masked_tmp}"
  if cdo -s showname "${src}" | tr ' ' '\n' | grep -Fxq "${QC_MASK_NAME}"; then
    # Select the named scientific field, not every variable except the mask:
    # old CDO products can also contain detached climatology-bounds arrays.
    cdo -L -O ${output_args[@]+"${output_args[@]}"} "${method},${gridfile}" -selname,"${VAR}" "${src}" "${data_tmp}"
    cdo -L -O ${output_args[@]+"${output_args[@]}"} "remapnn,${gridfile}" -selname,"${QC_MASK_NAME}" "${src}" "${mask_tmp}"
    cdo -L -O ${output_args[@]+"${output_args[@]}"} ifthen -selname,"${QC_MASK_NAME}" "${mask_tmp}" -selname,"${VAR}" "${data_tmp}" "${masked_tmp}"
    cdo -L -O ${output_args[@]+"${output_args[@]}"} merge -selname,"${VAR}" "${masked_tmp}" -selname,"${QC_MASK_NAME}" "${mask_tmp}" "${dst}"
    rm -f "${data_tmp}" "${mask_tmp}" "${masked_tmp}"
  else
    cdo -L -O ${output_args[@]+"${output_args[@]}"} "${method},${gridfile}" -selname,"${fields}" "${src}" "${dst}"
  fi

  # CDO may preserve the raw climatology-bounds values while changing the
  # time reference units to the midpoint. Copy the small time coordinate and
  # its referenced bounds back from the scientifically identical source grid
  # so the remapped file decodes to the original climatology window.
  python3 - "${src}" "${dst}" <<'PY_RESTORE_CLIMATOLOGY_TIME'
import sys
import numpy as np

from netCDF4 import Dataset

source_path, destination_path = sys.argv[1:]

with Dataset(source_path) as source, Dataset(destination_path, "r+") as destination:
    if "o2_fractional_applied" in source.variables:
        from oxygen_transfer import restore_output
        restore_output(source, destination)
    # CDO merge (used to reattach the categorical QC mask) can discard the
    # scientific globals as well as changing time encoding. Restore these from
    # the source whose values were remapped, leaving CDO's history intact.
    for name in source.ncattrs():
        if name.startswith(("climatology_", "downscaling_")) or name == "log_ratio_qc_mask_variable":
            destination.setncattr(name, source.getncattr(name))
    if "time" not in source.variables or "time" not in destination.variables:
        raise ValueError("Cannot preserve climatology metadata without time variables")

    source_time = source.variables["time"]
    destination_time = destination.variables["time"]
    source_bounds_name = str(getattr(source_time, "climatology", "")).strip()
    destination_bounds_name = str(getattr(destination_time, "climatology", "")).strip()

    if not source_bounds_name:
        # A non-climatological time coordinate has no bounds to restore.
        raise SystemExit(0)
    if source_bounds_name not in source.variables:
        raise ValueError(
            f"Source time coordinate references missing bounds variable "
            f"{source_bounds_name!r}: {source_path}"
        )
    period_product = getattr(source, 'climatology_product_type', '') in ('monthly', 'seasonal')
    if period_product and source_bounds_name != 'time_bnds':
        raise ValueError('Climatology source must use canonical time_bnds')
    if source_bounds_name == 'time_bnds':
        previous_bounds_name = destination_bounds_name or getattr(destination_time, 'bounds', '')
        destination_bounds_name = 'time_bnds'
        if (destination_bounds_name not in destination.variables and previous_bounds_name
                and previous_bounds_name in destination.variables):
            # Rename the referenced CDO bounds instead of leaving a detached
            # copy behind when canonicalizing the linkage.
            destination.renameVariable(previous_bounds_name, destination_bounds_name)
        if destination_bounds_name not in destination.variables:
            reference = source.variables[source_bounds_name]
            for dim in reference.dimensions:
                if dim not in destination.dimensions:
                    destination.createDimension(dim, len(source.dimensions[dim]))
            # xarray may encode day coordinates as int64, which strict
            # NETCDF4_CLASSIC cannot create. CF time/bounds use float64 here;
            # exact read-back comparisons below protect their numeric values.
            if reference.dtype.kind in 'iu' and np.any((reference[:] > 2**53) | (reference[:] < -2**53)):
                raise ValueError('Time bounds exceed the exact float64 integer range')
            destination.createVariable(destination_bounds_name, 'f8', reference.dimensions)
        if 'bounds' in destination_time.ncattrs():
            destination_time.delncattr('bounds')
    if not destination_bounds_name or destination_bounds_name not in destination.variables:
        raise ValueError(
            f"Remapped time coordinate lacks its referenced climatology bounds: "
            f"{destination_path}"
        )

    source_bounds = source.variables[source_bounds_name]
    destination_bounds = destination.variables[destination_bounds_name]
    if source_time.shape != destination_time.shape:
        raise ValueError(
            f"Time shape changed during remap: {source_time.shape} -> "
            f"{destination_time.shape}"
        )
    if source_bounds.shape != destination_bounds.shape:
        raise ValueError(
            f"Climatology-bounds shape changed during remap: "
            f"{source_bounds.shape} -> {destination_bounds.shape}"
        )

    destination_time[:] = source_time[:]
    destination_bounds[:] = source_bounds[:]

    for name in source_time.ncattrs():
        if name not in {"_FillValue", "climatology"}:
            destination_time.setncattr(name, source_time.getncattr(name))
    destination_time.setncattr("climatology", destination_bounds_name)

    for name in source_bounds.ncattrs():
        if name != "_FillValue":
            destination_bounds.setncattr(name, source_bounds.getncattr(name))

    # Remapping changes locations, not units or the application formula. Avoid
    # copying source-grid coordinate references or statistics onto the new grid.
    scientific_attributes = ('units', 'standard_name', 'long_name', 'positive',
                             'anomaly_mode', 'anomaly_apply_formula', 'delta_mode', 'delta_formula')
    for name, variable in source.variables.items():
        if name in source.dimensions or name in ('time', source_bounds_name) or name not in destination.variables:
            continue
        for attribute in scientific_attributes:
            if attribute in variable.ncattrs():
                destination.variables[name].setncattr(attribute, variable.getncattr(attribute))

    if period_product and (source_time.units != source_bounds.units or source_time.calendar != source_bounds.calendar):
        raise ValueError('Source time and climatology bounds have inconsistent encoding')
    np.testing.assert_array_equal(destination_time[:], source_time[:])
    np.testing.assert_array_equal(destination_bounds[:], source_bounds[:])
    if period_product and (destination_time.units != destination_bounds.units or destination_time.calendar != destination_bounds.calendar):
        raise ValueError('Remapped time and climatology bounds have inconsistent encoding')

    destination.sync()
    print(
        f"[META ] Restored time and {destination_bounds_name} from "
        f"{source_bounds_name}"
    )
PY_RESTORE_CLIMATOLOGY_TIME
}

echo "============================================================"
echo "Starting baseline + anomaly addition with coastal fill"
echo "DATASET LABEL        : ${DATASET_LABEL}"
echo "VAR                  : ${VAR}"
echo "BASELINE FILE        : ${BASELINE_FILE}"
echo "ANOMALY FILE         : ${ANOMALY_FILE}"
echo "OUT DIR              : ${OUT_DIR}"
echo "TMP DIR              : ${TMP_DIR}"
echo "OUT PREFIX           : ${OUT_PREFIX}"
echo "FUTURE TAG           : ${FUTURE_TAG}"
echo "OUT SUFFIX           : ${OUT_SUFFIX}"
echo "NATIVE SUFFIX        : ${NATIVE_SUFFIX:-<none>}"
echo "ANOMALY MODE         : ${ANOMALY_MODE}"
echo "WRITE NATIVE         : ${WRITE_NATIVE_OUTPUT}"
echo "FILL TOP MISSING     : ${FILL_TOP_MISSING}"
echo "FILL TOP ANOMALY     : ${FILL_TOP_MISSING_ANOMALY}"
echo "WRITE FILLED ANOM    : ${WRITE_FILLED_ANOM}"
echo "OUTPUT TIME START    : ${OUTPUT_TIME_START:-<unchanged>}"
echo "OUTPUT TIME END      : ${OUTPUT_TIME_END:-<unchanged>}"
echo "REMAP ANOM TO TARGET : ${REMAP_ANOMALY_TO_BASELINE}"
echo "COASTAL FILL         : ${COASTAL_FILL}"
echo "COASTAL FILL METHOD  : ${COASTAL_FILL_METHOD}"
echo "COASTAL FILL STEPS   : ${COASTAL_FILL_MAX_STEPS}"
echo "COASTAL FILL POWER   : ${COASTAL_FILL_WEIGHT_POWER}"
echo "COASTAL FILL DONORS  : ${COASTAL_FILL_MIN_DONORS}"
echo "COASTAL MASK FILE    : ${COASTAL_MASK_FILE:-<baseline finite mask>}"
echo "COASTAL MASK VAR     : ${COASTAL_MASK_VAR:-<auto>}"
echo "FILL BASELINE GAPS   : ${FILL_BASELINE_COASTAL_GAPS}"
echo "REQUIRE COMPLETE FILL: ${COASTAL_FILL_REQUIRE_COMPLETE}"
echo "COMPLETE FALLBACK VAL: ${COASTAL_FILL_COMPLETE_FALLBACK_VALUE}"
if [[ "$REMAP_ANOMALY_TO_BASELINE" == "yes" ]]; then
  echo "ANOM GRIDFILE        : ${ANOMALY_GRIDFILE}"
  echo "ANOM REGRID METHOD   : ${ANOMALY_REGRID_METHOD}"
  if [[ "$ANOMALY_REGRID_METHOD" == "auto" ]]; then
    echo "ANOM AUTO REGULAR    : ${ANOMALY_AUTO_METHOD_DEFAULT}"
    echo "ANOM AUTO CURVILIN   : ${ANOMALY_AUTO_METHOD_CURVILINEAR}"
  fi
fi
echo "REGRID OUTPUT        : ${REGRID_OUTPUT}"
if [[ "$REGRID_OUTPUT" == "yes" ]]; then
  echo "FINAL REGRID METHOD  : ${REGRID_METHOD}"
  echo "FINAL REGRID GRID    : ${REGRID_GRIDFILE}"
  echo "FINAL REGRID OUT DIR : ${REGRID_OUT_DIR}"
  echo "FINAL REGRID SUFFIX  : ${REGRID_SUFFIX}"
fi
echo "============================================================"

echo "[STEP1] Clearing temporary files; retaining existing products until replacement succeeds"
rm -f "${TMP_NATIVE}" "${TMP_ANOM_TARGET}"
if [[ "$REGRID_OUTPUT" == "yes" ]]; then
  rm -f "${TMP_REGRID}"
fi

ANOMALY_FOR_PYTHON="${ANOMALY_FILE}"
if [[ "$REMAP_ANOMALY_TO_BASELINE" == "yes" ]]; then
  echo "[STEP2] Remapping anomaly onto the trusted baseline grid"
  anom_method="$(resolve_anomaly_method "${ANOMALY_FILE}")"
  echo "INFO: anomaly remap method resolved to: ${anom_method}"
  remap_preserving_qc_mask \
    "${ANOMALY_FILE}" "${TMP_ANOM_TARGET}" "${anom_method}" \
    "${ANOMALY_GRIDFILE}" "${TMP_ANOM_TARGET%.nc}.work" o2_model_historical
  ANOMALY_FOR_PYTHON="${TMP_ANOM_TARGET}"
  echo "[DONE ] ${TMP_ANOM_TARGET}"
fi

echo "[STEP3] Filling coastal anomaly gaps on the target wet mask and adding to baseline"
python3 - <<PY
import numpy as np
import xarray as xr
from collections import deque

baseline_file = "${BASELINE_FILE}"
anomaly_file = "${ANOMALY_FOR_PYTHON}"
anomaly_mode = "${ANOMALY_MODE}"
output_bounds_spec = "${OUTPUT_BOUNDS_SPEC}"
anomaly_scale_spec = "${ANOMALY_SCALE_SPEC}"
coastal_mask_file = "${COASTAL_MASK_FILE}"
coastal_mask_var = "${COASTAL_MASK_VAR}"
tmp_native = "${TMP_NATIVE}"
write_native = "${WRITE_NATIVE_OUTPUT}" == "yes"
fill_top_missing = "${FILL_TOP_MISSING}" == "yes"
fill_top_missing_anomaly = "${FILL_TOP_MISSING_ANOMALY}" == "yes"
write_filled_anom = "${WRITE_FILLED_ANOM}" == "yes"
filled_anom_file = "${FILLED_ANOM_FILE}"
coastal_fill = "${COASTAL_FILL}" == "yes"
coastal_fill_method = "${COASTAL_FILL_METHOD}"
fill_baseline_coastal_gaps = "${FILL_BASELINE_COASTAL_GAPS}" == "yes"
coastal_fill_require_complete = "${COASTAL_FILL_REQUIRE_COMPLETE}" == "yes"
coastal_fill_complete_fallback_value = float("${COASTAL_FILL_COMPLETE_FALLBACK_VALUE}")
coastal_fill_max_steps = int("${COASTAL_FILL_MAX_STEPS}")
coastal_fill_weight_power = float("${COASTAL_FILL_WEIGHT_POWER}")
coastal_fill_min_donors = int("${COASTAL_FILL_MIN_DONORS}")
output_time_start = "${OUTPUT_TIME_START}"
output_time_end = "${OUTPUT_TIME_END}"

ds_base = xr.open_dataset(baseline_file)
ds_anom = xr.open_dataset(anomaly_file)
ds_mask = xr.open_dataset(coastal_mask_file) if coastal_mask_file else None

def pick_main_var(ds, requested=None):
    if requested:
        if requested not in ds.data_vars:
            raise ValueError(
                f"Requested variable {requested!r} not found in dataset: {list(ds.data_vars)}"
            )
        return requested
    candidates = [
        v for v in ds.data_vars
        if "bnds" not in v.lower() and "bounds" not in v.lower()
    ]
    if not candidates:
        raise ValueError(f"No valid data variable found in dataset: {list(ds.data_vars)}")
    return candidates[0]

def parse_output_bounds(spec, var_name):
    for item in str(spec).split():
        parts = item.split(":")
        if len(parts) != 3:
            raise ValueError(
                "OUTPUT_BOUNDS_SPEC entries must use var:min:max format; "
                f"bad entry: {item}"
            )
        name, min_text, max_text = parts
        if name != var_name:
            continue
        lower = float(min_text) if min_text != "" else None
        upper = float(max_text) if max_text != "" else None
        if lower is not None and upper is not None and lower > upper:
            raise ValueError(
                f"Invalid OUTPUT_BOUNDS_SPEC for {var_name}: lower > upper"
            )
        return lower, upper
    return None, None

def parse_anomaly_scale(spec, var_name):
    for item in str(spec).split():
        parts = item.split(":")
        if len(parts) != 2:
            raise ValueError(
                "ANOMALY_SCALE_SPEC entries must use var:scale format; "
                f"bad entry: {item}"
            )
        name, scale_text = parts
        if name != var_name:
            continue
        return float(scale_text)
    return 1.0

def fill_top_columns(flat, anchor, flags=None):
    """Copy the first supported donor upwards without bridging a missing change."""
    unseen = np.ones(flat.shape[1], dtype=bool)
    count, first = 0, None
    for k, row in enumerate(anchor):
        new = unseen & np.isfinite(row)
        if not new.any():
            continue
        if first is None:
            first = k
        # Mark the baseline boundary even when there is no projection here.
        unseen[new] = False
        if not k:
            continue
        cols = np.flatnonzero(new & np.isfinite(flat[k]))
        if not cols.size:
            continue
        for level in range(k):
            dest = cols[~np.isfinite(flat[level, cols])]
            flat[level, dest] = flat[k, dest]
            if flags is not None:
                flags[level, dest] = flags[k, dest]
            count += dest.size
    return count, first


def set_climatology_time(ds, start_text, end_text):
    if not start_text and not end_text:
        return ds
    if not start_text or not end_text:
        raise ValueError("OUTPUT_TIME_START and OUTPUT_TIME_END must be set together")

    start = np.datetime64(start_text)
    end = np.datetime64(end_text)
    if end < start:
        raise ValueError(
            f"OUTPUT_TIME_END is before OUTPUT_TIME_START: {start_text} > {end_text}"
        )

    # Use the same day origin for both variables. Otherwise xarray can
    # choose the midpoint for time and the first day for its bounds.
    days = int((end - start) / np.timedelta64(1, "D"))
    units = dict(units=f"days since {start} 00:00:00", calendar="proleptic_gregorian")
    if "time" in ds.dims and ds.sizes["time"] != 1:
        raise ValueError(f"Expected singleton climatology time, got {ds.sizes['time']}")
    if "time" not in ds.dims:
        ds = ds.expand_dims("time")
    # The baseline may contain detached historical bounds from CDO.
    stale = [k for k in ds.variables if k in ("time_bnds", "time_bounds")
             or k.startswith(("climatology_bnds", "time_bnds_"))]
    out = ds.drop_vars(stale).assign_coords(time=("time", [float(days // 2)]))
    out.time.attrs = dict(units, standard_name="time", long_name="climatology time",
                          axis="T", climatology="time_bnds")
    out["time_bnds"] = (("time", "bnds"), np.array([[0., days]]), units)
    # The hindcast may span fewer years than the projection. Its period
    # labels and timestep count must never describe the future product.
    out.attrs = {k: v for k, v in out.attrs.items() if not k.startswith("climatology_")}
    out.attrs["climatology_window_start"] = start_text
    out.attrs["climatology_window_end"] = end_text
    out.attrs["climatology_time_policy"] = (
        "time coordinate set to midpoint of output climatology window; "
        "the variable referenced by time:climatology stores the configured window bounds"
    )
    return out

def infer_xy_dims(da):
    preferred = [
        ("lat", "lon"),
        ("latitude", "longitude"),
        ("y", "x"),
    ]
    dims_lower = {d.lower(): d for d in da.dims}
    for y_name, x_name in preferred:
        if y_name in dims_lower and x_name in dims_lower:
            return dims_lower[y_name], dims_lower[x_name]
    if da.ndim < 2:
        raise ValueError(f"Expected at least two dims to infer horizontal axes: {da.dims}")
    return da.dims[-2], da.dims[-1]

def validate_spatial_coordinates(reference, candidate, label, allow_broadcast=False):
    """Check locations before positional arithmetic; climatology time may differ."""
    ref_dims = set(reference.dims) - {"time"}
    other_dims = set(candidate.dims) - {"time"}
    if other_dims - ref_dims or (not allow_broadcast and ref_dims != other_dims):
        raise ValueError(f"{label}: spatial dimensions differ: {reference.dims} vs {candidate.dims}")
    for dim in other_dims:
        if reference.sizes[dim] != candidate.sizes[dim]:
            raise ValueError(f"{label}: size mismatch for {dim}")
        if dim not in reference.coords or dim not in candidate.coords:
            raise ValueError(f"{label}: missing coordinate for spatial dimension {dim}")
    # Compare dimension coordinates and auxiliary latitude/longitude coordinates.
    # Restrict a broadcast mask to the dimensions it actually supplies.
    names = {name for array in (reference, candidate) for name, coord in array.coords.items()
             if coord.dims and "time" not in coord.dims and set(coord.dims) <= other_dims}
    for name in sorted(names):
        if name not in reference.coords or name not in candidate.coords:
            raise ValueError(f"{label}: spatial coordinate {name} is missing in one input")
        left, right = reference.coords[name], candidate.coords[name]
        if set(left.dims) != set(right.dims):
            raise ValueError(f"{label}: coordinate dimensions differ for {name}")
        right = right.transpose(*left.dims)
        if not np.array_equal(left.values, right.values):
            raise ValueError(f"{label}: coordinate values/order differ for {name}; verify the prepared grids")
        for attribute in ("units", "positive"):
            if left.attrs.get(attribute, "") != right.attrs.get(attribute, ""):
                raise ValueError(f"{label}: {attribute} differs for {name}; no automatic conversion is performed")
    for array in (reference, candidate):
        if "time" in array.dims and array.sizes["time"] != 1:
            raise ValueError(f"{label}: expected singleton climatology time")

def align_to_base_dims(da, da_base, label):
    # A 2D external mask may broadcast over depth; supplied locations must match.
    validate_spatial_coordinates(da_base, da, label, allow_broadcast=True)
    aligned = da.copy()
    extra_dims = [d for d in aligned.dims if d not in da_base.dims]
    for dim in extra_dims:
        if aligned.sizes.get(dim) == 1:
            aligned = aligned.isel({dim: 0}, drop=True)
        else:
            raise ValueError(
                f"{label} has unsupported dimension {dim!r}; "
                f"expected subset of baseline dims {da_base.dims}"
            )

    for dim in da_base.dims:
        if dim in aligned.dims and dim in da_base.coords:
            aligned = aligned.assign_coords({dim: da_base.coords[dim]})
        elif dim not in aligned.dims:
            coord = da_base.coords[dim] if dim in da_base.coords else np.arange(da_base.sizes[dim])
            aligned = aligned.expand_dims({dim: coord})

    return aligned.transpose(*da_base.dims)

_fill_geometry_cache = {}

def build_fill_geometry(max_steps, weight_power):
    key = (int(max_steps), float(weight_power))
    cached = _fill_geometry_cache.get(key)
    if cached is not None:
        return cached

    offsets = []
    max_radius = max(1, int(max_steps))
    for dy in range(-max_radius, max_radius + 1):
        for dx in range(-max_radius, max_radius + 1):
            if dy == 0 and dx == 0:
                continue
            radius = max(abs(dy), abs(dx))
            if radius > max_radius:
                continue
            dist = float(np.hypot(dy, dx))
            offsets.append((radius, dist, dy, dx))

    offsets.sort(key=lambda item: (item[0], item[1]))

    radii = np.array([item[0] for item in offsets], dtype=np.int16)
    dy = np.array([item[2] for item in offsets], dtype=np.int16)
    dx = np.array([item[3] for item in offsets], dtype=np.int16)
    dist = np.array([item[1] for item in offsets], dtype=float)
    weights = 1.0 / np.power(dist, float(weight_power))

    radius_cutoffs = np.zeros(max_radius + 1, dtype=np.int32)
    for radius in range(1, max_radius + 1):
        radius_cutoffs[radius] = int(np.searchsorted(radii, radius, side="right"))

    geometry = {
        "max_radius": max_radius,
        "dy": dy,
        "dx": dx,
        "weights": weights,
        "radius_cutoffs": radius_cutoffs,
    }
    _fill_geometry_cache[key] = geometry
    return geometry

def fill_slice_nearest(data2d, wet2d, geometry):
    filled = np.array(data2d, dtype=float, copy=True)
    source = np.array(data2d, dtype=float, copy=True)
    wet = np.array(wet2d, dtype=bool, copy=False)
    pending_idx = np.argwhere(wet & ~np.isfinite(filled))
    if pending_idx.size == 0:
        return filled, 0

    max_radius = geometry["max_radius"]
    dy = geometry["dy"]
    dx = geometry["dx"]
    radius_cutoffs = geometry["radius_cutoffs"]

    padded_vals = np.pad(source, max_radius, mode="constant", constant_values=np.nan)
    padded_wet = np.pad(wet, max_radius, mode="constant", constant_values=False)
    filled_count = 0

    for iy, ix in pending_idx:
        py = iy + max_radius
        px = ix + max_radius
        found = False

        for radius in range(1, max_radius + 1):
            end = radius_cutoffs[radius]
            neigh_y = py + dy[:end]
            neigh_x = px + dx[:end]
            valid = padded_wet[neigh_y, neigh_x] & np.isfinite(padded_vals[neigh_y, neigh_x])
            if not np.any(valid):
                continue

            first = int(np.flatnonzero(valid)[0])
            filled[iy, ix] = float(padded_vals[neigh_y[first], neigh_x[first]])
            filled_count += 1
            found = True
            break

        if not found:
            continue

    return filled, filled_count

def check_donor_pair(change, history):
    if history is not None and not np.array_equal(np.isfinite(change), np.isfinite(history)):
        raise ValueError("Historical oxygen and change must share coastal donors")

def fill_slice_distance_weighted(data2d, wet2d, geometry, min_donors, history=None):
    """Fill D and, for oxygen, update its matching H slice in place."""
    check_donor_pair(data2d, history)
    source = np.asarray(data2d, dtype=float)
    filled = source.copy()
    wet = np.array(wet2d, dtype=bool, copy=False)
    pending_idx = np.argwhere(wet & ~np.isfinite(filled))
    if pending_idx.size == 0:
        return filled, 0

    max_radius = geometry["max_radius"]
    dy = geometry["dy"]
    dx = geometry["dx"]
    weights = geometry["weights"]
    radius_cutoffs = geometry["radius_cutoffs"]

    if not np.any(wet & np.isfinite(source)):
        return filled, 0

    target_donors = max(1, min_donors)
    filled_count = 0
    padded_vals = np.pad(source, max_radius, mode="constant", constant_values=np.nan)
    # Freeze the original donor set. No repaired cell can donate in this pass.
    padded_valid = np.pad(wet & np.isfinite(source), max_radius, constant_values=False)
    if history is not None:
        padded_history = np.pad(history, max_radius, constant_values=np.nan)

    for iy, ix in pending_idx:
        py = iy + max_radius
        px = ix + max_radius
        donor_mask = None
        chosen_end = 0

        for radius in range(1, max_radius + 1):
            end = radius_cutoffs[radius]
            neigh_y = py + dy[:end]
            neigh_x = px + dx[:end]
            valid = padded_valid[neigh_y, neigh_x]
            donor_count = int(valid.sum())
            if donor_count >= target_donors:
                donor_mask = valid
                chosen_end = end
                break
            if donor_mask is None and donor_count > 0:
                donor_mask = valid
                chosen_end = end

        if donor_mask is None or not np.any(donor_mask):
            continue

        neigh_y = py + dy[:chosen_end]
        neigh_x = px + dx[:chosen_end]
        donor_vals = padded_vals[neigh_y, neigh_x][donor_mask]
        donor_weights = weights[:chosen_end][donor_mask]
        weight_sum = donor_weights.sum()
        if not np.isfinite(weight_sum) or weight_sum <= 0.0:
            continue

        filled[iy, ix] = float(np.sum(donor_weights * donor_vals) / weight_sum)
        if history is not None:
            historical = padded_history[neigh_y, neigh_x][donor_mask]
            history[iy, ix] = float(np.sum(donor_weights * historical) / weight_sum)
        filled_count += 1

    return filled, filled_count

def fill_slice_require_complete(data2d, wet2d, history=None):
    """Propagate remaining missing wet cells from neighboring repaired donors.

    The bounded coastal fill above uses the source field as donors. This
    fallback is intentionally different: it completes any remaining wet-mask
    cells by letting already repaired anomaly cells become local donors.
    """
    filled = np.array(data2d, dtype=float, copy=True)
    wet = np.array(wet2d, dtype=bool, copy=False)
    check_donor_pair(filled, history)
    pending = wet & ~np.isfinite(filled)
    if not np.any(pending):
        return filled, 0, 0, 0

    if not np.any(wet & np.isfinite(filled)):
        return filled, 0, int(pending.sum()), 0

    ny, nx = filled.shape
    queued = np.zeros(filled.shape, dtype=bool)
    q = deque()

    def finite_wet_neighbors(iy, ix):
        y0 = max(0, iy - 1)
        y1 = min(ny, iy + 2)
        x0 = max(0, ix - 1)
        x1 = min(nx, ix + 2)
        values = filled[y0:y1, x0:x1]
        wet_window = wet[y0:y1, x0:x1]
        valid = wet_window & np.isfinite(values)
        if valid.size:
            valid[iy - y0, ix - x0] = False
        return (slice(y0, y1), slice(x0, x1)), valid

    for iy, ix in np.argwhere(pending):
        if finite_wet_neighbors(int(iy), int(ix))[1].any():
            q.append((int(iy), int(ix), 1))
            queued[iy, ix] = True

    total_added = 0
    max_wave = 0
    while q:
        iy, ix, wave = q.popleft()
        if not pending[iy, ix]:
            continue

        window, valid = finite_wet_neighbors(iy, ix)
        if not valid.any():
            continue

        # Both fields use the same FIFO wave and the same row-major reductions.
        filled[iy, ix] = float(np.mean(filled[window][valid]))
        if history is not None:
            history[iy, ix] = float(np.mean(history[window][valid]))
        pending[iy, ix] = False
        total_added += 1
        max_wave = max(max_wave, int(wave))

        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                yy = iy + dy
                xx = ix + dx
                if (
                    0 <= yy < ny
                    and 0 <= xx < nx
                    and pending[yy, xx]
                    and not queued[yy, xx]
                ):
                    q.append((yy, xx, wave + 1))
                    queued[yy, xx] = True

    remaining = int(pending.sum())
    return filled, total_added, remaining, max_wave

oxygen = "${VAR}" == "o2"
base_var = pick_main_var(ds_base, "o2" if oxygen else None)

anom_candidates = [
    v for v in ds_anom.data_vars
    if "bnds" not in v.lower()
    and "bounds" not in v.lower()
    and not v.endswith("_log_ratio_qc_valid")
]
if not anom_candidates:
    raise ValueError(f"No valid anomaly variable found in dataset: {list(ds_anom.data_vars)}")

zdim_names = ("depth", "depth_below_sea", "lev", "z_t")
anom_var = None
for v in anom_candidates:
    dims_lower = tuple(d.lower() for d in ds_anom[v].dims)
    if any(z in dims_lower for z in zdim_names):
        anom_var = v
        break
if anom_var is None:
    anom_var = anom_candidates[0]

if oxygen:
    anom_var = "o2"
    import oxygen_transfer as o2
    oxygen_scale = o2.check_pair(ds_anom)
    if o2.factor(ds_base[base_var].attrs.get("units")) != 1:
        raise ValueError("Oxygen hindcast must be in mmol/m³")
    if anomaly_mode != "additive" or parse_anomaly_scale(anomaly_scale_spec, base_var) != 1:
        raise ValueError("Use additive oxygen deltas without a manual scale")
    if parse_output_bounds(output_bounds_spec, base_var) != (None, None):
        raise ValueError("Manual bounds conflict with limited fractional decline")
    if coastal_fill_require_complete and coastal_fill_complete_fallback_value != 0:
        raise ValueError("Oxygen excludes unsupported changes and does not accept custom fallback values")

da_base = ds_base[base_var]
da_anom = ds_anom[anom_var]
qc_mask_var = f"{anom_var}_log_ratio_qc_valid"
da_qc_mask = None
if qc_mask_var in ds_anom:
    da_qc_mask = align_to_base_dims(ds_anom[qc_mask_var], da_base, "log-ratio QC mask")
da_mask = None
mask_var = None
if ds_mask is not None:
    mask_var = pick_main_var(ds_mask, coastal_mask_var or None)
    da_mask = align_to_base_dims(ds_mask[mask_var], da_base, "coastal mask")

# Check the remapped anomaly before assigning the baseline climatology time.
# This must not conceal reversed coordinates or a different depth grid.
validate_spatial_coordinates(da_base, da_anom, "baseline/anomaly")
da_anom_aligned = da_anom.copy()
for dim in da_base.dims:
    if dim in da_anom_aligned.dims and dim in da_base.coords:
        da_anom_aligned = da_anom_aligned.assign_coords({dim: da_base.coords[dim]})
da_anom_aligned = da_anom_aligned.transpose(*da_base.dims)

if oxygen:
    da_history = ds_anom[o2.HISTORY].transpose(*da_base.dims).assign_coords(da_anom_aligned.coords)

xy_dims = infer_xy_dims(da_base)
other_dims = [d for d in da_base.dims if d not in xy_dims]

coastal_fill_count = 0
coastal_force_fill_count = 0
coastal_force_remaining = 0
coastal_force_iterations = 0
coastal_force_fallback_count = 0
oxygen_no_donor = 0
filled_top_anomaly_count = 0
baseline_domain_extension_count = 0
baseline_fill_count = 0
da_base_filled = da_base
trace_sources = oxygen and write_filled_anom and coastal_fill
if coastal_fill:
    trans_base = da_base.transpose(*other_dims, *xy_dims)
    trans_anom = da_anom_aligned.transpose(*other_dims, *xy_dims)
    trans_mask = da_mask.transpose(*other_dims, *xy_dims) if da_mask is not None else None

    base_arr = np.array(trans_base.values, dtype=float, copy=True)
    anom_arr = np.array(trans_anom.values, dtype=float, copy=True)
    mask_arr = np.array(trans_mask.values, copy=False) if trans_mask is not None else None

    flat_base = base_arr.reshape((-1,) + base_arr.shape[-2:])
    flat_anom = anom_arr.reshape((-1,) + anom_arr.shape[-2:])
    # The same finite mask and deterministic donor search apply to D and H.
    if oxygen:
        history_arr = np.array(da_history.transpose(*other_dims, *xy_dims).values,
                               dtype=float, copy=True)
        flat_history = history_arr.reshape(flat_anom.shape)
    if trace_sources:
        # Diagnostic only. Negative codes identify non-vertical paths.
        origin = np.full(anom_arr.shape, -3, dtype=np.int16)
        flat_origin = origin.reshape(flat_anom.shape)
    flat_mask = (
        mask_arr.reshape((-1,) + mask_arr.shape[-2:])
        if mask_arr is not None
        else None
    )
    fill_geometry = build_fill_geometry(
        coastal_fill_max_steps,
        coastal_fill_weight_power,
    )

    for idx in range(flat_anom.shape[0]):
        baseline_valid_mask = np.isfinite(flat_base[idx])
        if flat_mask is not None:
            external_wet_mask = np.isfinite(flat_mask[idx])
            wet_mask = external_wet_mask | baseline_valid_mask
            baseline_domain_extension_count += int((baseline_valid_mask & ~external_wet_mask).sum())
        else:
            wet_mask = baseline_valid_mask

        if fill_baseline_coastal_gaps:
            if coastal_fill_method == "nearest":
                filled_base_slice, added_base = fill_slice_nearest(
                    flat_base[idx], wet_mask, fill_geometry
                )
            else:
                filled_base_slice, added_base = fill_slice_distance_weighted(
                    flat_base[idx],
                    wet_mask,
                    fill_geometry,
                    coastal_fill_min_donors,
                )
            flat_base[idx] = filled_base_slice
            baseline_fill_count += added_base

        if coastal_fill_method == "nearest":
            filled_slice, added = fill_slice_nearest(flat_anom[idx], wet_mask, fill_geometry)
            if oxygen:
                flat_history[idx], _ = fill_slice_nearest(flat_history[idx], wet_mask, fill_geometry)
        else:
            filled_slice, added = fill_slice_distance_weighted(
                flat_anom[idx], wet_mask, fill_geometry, coastal_fill_min_donors,
                flat_history[idx] if oxygen else None,
            )
        if trace_sources:
            flat_origin[idx][~np.isfinite(flat_anom[idx]) & np.isfinite(filled_slice)] = -4
        flat_anom[idx] = filled_slice
        coastal_fill_count += added

    if fill_top_missing_anomaly:
        zdim_anom_candidates = [d for d in trans_anom.dims if d.lower() in zdim_names]
        if zdim_anom_candidates:
            zdim_anom = zdim_anom_candidates[0]
            zaxis = trans_anom.dims.index(zdim_anom)
            moved = np.moveaxis(anom_arr, zaxis, 0)
            moved_shape = moved.shape
            if oxygen:
                top_h = np.moveaxis(history_arr, zaxis, 0).reshape(moved_shape[0], -1)
            flat_anom_top = moved.reshape(moved_shape[0], -1)
            if trace_sources:
                top_origin = np.moveaxis(origin, zaxis, 0).reshape(flat_anom_top.shape)

            first_valid_indices = np.full(flat_anom_top.shape[1], -1, dtype=int)
            donor_values = np.full(flat_anom_top.shape[1], np.nan, dtype=float)
            for level_idx in range(flat_anom_top.shape[0]):
                finite = np.isfinite(flat_anom_top[level_idx])
                newly_valid = (first_valid_indices < 0) & finite
                if np.any(newly_valid):
                    first_valid_indices[newly_valid] = level_idx
                    donor_values[newly_valid] = flat_anom_top[level_idx, newly_valid]

            for level_idx in range(flat_anom_top.shape[0]):
                fill_mask = (
                    (first_valid_indices > level_idx)
                    & ~np.isfinite(flat_anom_top[level_idx])
                    & np.isfinite(donor_values)
                )
                if np.any(fill_mask):
                    flat_anom_top[level_idx, fill_mask] = donor_values[fill_mask]
                    if oxygen:
                        top_h[level_idx, fill_mask] = top_h[first_valid_indices[fill_mask], fill_mask]
                    if trace_sources:
                        top_origin[level_idx, fill_mask] = first_valid_indices[fill_mask]
                    filled_top_anomaly_count += int(fill_mask.sum())

            anom_arr[...] = np.moveaxis(flat_anom_top.reshape(moved_shape), 0, zaxis)
            if trace_sources:
                origin[...] = np.moveaxis(top_origin.reshape(moved_shape), 0, zaxis)
            if oxygen:
                history_arr[...] = np.moveaxis(top_h.reshape(moved_shape), 0, zaxis)

    if coastal_fill_require_complete:
        for idx in range(flat_anom.shape[0]):
            baseline_valid_mask = np.isfinite(flat_base[idx])
            if flat_mask is not None:
                external_wet_mask = np.isfinite(flat_mask[idx])
                wet_mask = external_wet_mask | baseline_valid_mask
            else:
                wet_mask = baseline_valid_mask

            completed_slice, forced_added, forced_remaining, forced_iterations = fill_slice_require_complete(
                flat_anom[idx], wet_mask, flat_history[idx] if oxygen else None,
            )
            if trace_sources:
                flat_origin[idx][~np.isfinite(flat_anom[idx]) & np.isfinite(completed_slice)] = -2
            flat_anom[idx] = completed_slice
            coastal_force_fill_count += forced_added
            coastal_force_iterations = max(coastal_force_iterations, forced_iterations)
            if forced_remaining > 0:
                fallback_mask = wet_mask & ~np.isfinite(flat_anom[idx])
                fallback_count = int(fallback_mask.sum())
                if trace_sources:
                    flat_origin[idx][fallback_mask] = -1
                if oxygen:
                    # Keep both H and D missing. Actual zero changes remain finite.
                    oxygen_no_donor += fallback_count
                    continue
                flat_anom[idx][fallback_mask] = coastal_fill_complete_fallback_value
                coastal_force_fallback_count += fallback_count
                completed_remaining = int((wet_mask & ~np.isfinite(flat_anom[idx])).sum())
                coastal_force_remaining += completed_remaining

    if coastal_fill_require_complete and coastal_force_remaining > 0:
        raise ValueError(
            "COASTAL_FILL_REQUIRE_COMPLETE=yes, but some wet-mask anomaly cells "
            f"remain missing after fallback assignment: remaining={coastal_force_remaining}"
        )

    if oxygen:
        da_history = xr.DataArray(history_arr, dims=trans_anom.dims).transpose(*da_base.dims)
    da_base_filled = xr.DataArray(
        flat_base.reshape(base_arr.shape),
        coords=trans_base.coords,
        dims=trans_base.dims,
        attrs=da_base.attrs,
        name=da_base.name,
    ).transpose(*da_base.dims)

    da_anom_filled = xr.DataArray(
        flat_anom.reshape(anom_arr.shape),
        coords=trans_anom.coords,
        dims=trans_anom.dims,
        attrs=da_anom_aligned.attrs,
        name=da_anom_aligned.name,
    ).transpose(*da_base.dims)
else:
    da_anom_filled = da_anom_aligned

anomaly_scale_factor = parse_anomaly_scale(anomaly_scale_spec, base_var)
if anomaly_scale_factor != 1.0:
    da_anom_filled = da_anom_filled * anomaly_scale_factor

if oxygen:
    anomaly_scale_factor = oxygen_scale
    corrected, fractional = o2.transfer(da_base_filled.values, da_history.values,
                                        da_anom_filled.values, oxygen_scale)
    da_out = da_base.copy(data=corrected)
    flag = da_base.copy(data=fractional)
elif anomaly_mode == "additive":
    da_out = da_base_filled + da_anom_filled
elif anomaly_mode == "log_ratio":
    valid_log_apply = (
        np.isfinite(da_base_filled)
        & np.isfinite(da_anom_filled)
        & (da_base_filled > 0)
    )
    da_out = xr.where(valid_log_apply, da_base_filled * np.exp(da_anom_filled), np.nan)
else:
    raise ValueError(f"Unsupported anomaly mode: {anomaly_mode}")

output_attrs = da_base.attrs.copy()
output_attrs.update({
    "anomaly_mode": anomaly_mode,
    "anomaly_apply_formula": (
        "baseline + anomaly"
        if anomaly_mode == "additive"
        else "baseline * exp(anomaly)"
    ),
})
if oxygen:
    output_attrs.update(oxygen_transfer_method=o2.METHOD, oxygen_scale_factor=oxygen_scale,
                        oxygen_ensemble_support="exclude_missing_change",
                        anomaly_apply_formula="B*(H+D)/H if D<0 and B<H else B+D (mmol/m3)")
da_out = xr.DataArray(
    np.asarray(da_out.transpose(*da_base.dims).values),
    coords=da_base.coords,
    dims=da_base.dims,
    attrs=output_attrs,
    name=base_var,
)
da_out.attrs.pop("coordinates", None)
da_out.encoding.pop("coordinates", None)

filled_top_count = 0
first_valid_index = None

if fill_top_missing:
    zdim_out_candidates = [d for d in da_out.dims if d.lower() in zdim_names]
    if not zdim_out_candidates:
        print(f"TOP FILL SKIPPED      : no vertical dimension in output dims {da_out.dims}")
    else:
        zdim_out = zdim_out_candidates[0]

        other_dims_out = [d for d in da_out.dims if d != zdim_out]
        if not other_dims_out:
            raise ValueError(f"Output must have dimensions beyond vertical dim {zdim_out}")

        transposed = da_out.transpose(zdim_out, *other_dims_out)
        arr = transposed.values
        nlev = arr.shape[0]
        flat = arr.reshape(nlev, -1)
        if oxygen:
            flat_flags = flag.transpose(*transposed.dims).values.reshape(flat.shape)

        anchor = flat
        if oxygen and oxygen_no_donor:
            anchor = da_base_filled.transpose(*transposed.dims).values.reshape(flat.shape)
        filled_top_count, first_valid_index = fill_top_columns(
            flat, anchor, flat_flags if oxygen else None)

        if oxygen:
            flag = xr.DataArray(flat_flags.reshape(arr.shape), dims=transposed.dims).transpose(*da_base.dims)
        filled_arr = flat.reshape(arr.shape)
        da_out = xr.DataArray(
            filled_arr,
            coords=transposed.coords,
            dims=transposed.dims,
            attrs=da_out.attrs,
            name=da_out.name,
        ).transpose(*da_base.dims)

# Reapply the categorical scientific QC mask after all operational gap filling.
# Ordinary coastline/model-mask gaps may be filled, but factor-rejected cells
# must remain missing so they do not contribute to the individual model or its
# ensemble statistics.
qc_rejected_output_count = 0
if da_qc_mask is not None:
    qc_valid = np.asarray(da_qc_mask.values) >= 0.5
    qc_rejected_output_count = int((~qc_valid).sum())
    da_out = xr.where(qc_valid, da_out, np.nan)
    da_out.attrs.update(output_attrs)

output_lower_bound, output_upper_bound = parse_output_bounds(output_bounds_spec, base_var)
bounded_below_count = 0
bounded_above_count = 0
if output_lower_bound is not None:
    below_mask = np.isfinite(da_out) & (da_out < output_lower_bound)
    bounded_below_count = int(below_mask.sum().item())
    da_out = xr.where(below_mask, output_lower_bound, da_out)
if output_upper_bound is not None:
    above_mask = np.isfinite(da_out) & (da_out > output_upper_bound)
    bounded_above_count = int(above_mask.sum().item())
    da_out = xr.where(above_mask, output_upper_bound, da_out)
if output_lower_bound is not None or output_upper_bound is not None:
    da_out.attrs["output_bounds_applied"] = (
        f"lower={output_lower_bound}, upper={output_upper_bound}"
    )
# xr.where attribute retention depends on library defaults. Clipping changes
# values, not their units or the anomaly-application formula.
da_out.attrs.update(output_attrs)

ds_out = ds_base.copy()
ds_out[base_var] = da_out
ds_out = set_climatology_time(ds_out, output_time_start, output_time_end)
if (output_time_start and ds_anom.attrs.get("climatology_window_start") == output_time_start
        and ds_anom.attrs.get("climatology_window_end") == output_time_end
        and "climatology_selected_timesteps" in ds_anom.attrs):
    ds_out.attrs["climatology_selected_timesteps"] = ds_anom.attrs["climatology_selected_timesteps"]
if "${ADD_MONTH}${ADD_SEASON}":
    # The baseline spans historical years; the final product represents the
    # future named month or season. Carry its product/count metadata from the anomaly.
    ds_out.attrs.update({key: value for key, value in ds_anom.attrs.items()
                         if key.startswith("climatology_")})
    ds_out.attrs.update({
        "downscaling_baseline_file": "${ADD_BASELINE_SOURCE:-$BASELINE_FILE}",
        "downscaling_anomaly_file": "${ADD_ANOMALY_SOURCE:-$ANOMALY_FILE}",
        "downscaling_coastal_mask_file": "${ADD_COASTAL_MASK_SOURCE:-$COASTAL_MASK_FILE}",
    })
if oxygen:
    ds_out[o2.FLAG] = (da_base.dims, flag.values, dict(
        units="1", long_name="Fractional oxygen decline applied",
        flag_values=np.array([0, 1], dtype="f4"), flag_meanings="additive fractional_decline"))
    print(f"OXYGEN FRACTIONAL     : {int(np.nansum(flag.values, dtype=float))}")
if da_qc_mask is not None:
    qc_values = (np.asarray(da_qc_mask.values) >= 0.5).astype(np.int8)
    qc_coords = {
        dim: ds_out.coords[dim] if dim in ds_out.coords else da_base.coords[dim]
        for dim in da_base.dims
    }
    ds_out[qc_mask_var] = xr.DataArray(
        qc_values,
        coords=qc_coords,
        dims=da_base.dims,
        name=qc_mask_var,
        attrs=dict(da_qc_mask.attrs),
    )
    ds_out[qc_mask_var].attrs.update({
        "long_name": "Log-ratio factor quality-control validity mask",
        "flag_values": np.array([0, 1], dtype=np.int8),
        "flag_meanings": "factor_rejected factor_accepted_or_not_evaluated",
    })
    ds_out.attrs["log_ratio_qc_mask_variable"] = qc_mask_var
ds_out[base_var].attrs.pop("coordinates", None)
ds_out[base_var].encoding.pop("coordinates", None)
for coord_name in ds_out.coords:
    ds_out[coord_name].attrs.pop("coordinates", None)
    ds_out[coord_name].encoding.pop("coordinates", None)

# FLAG: the final native downscaled output is intentionally rewritten as
# NetCDF4 with zlib compression. Old/new file sizes are not a reliable
# coverage check; compare valid/missing cell counts instead.
encoding = {base_var: {"zlib": True, "complevel": 1}}
if oxygen:
    # Restore and validate one horizontal layer at a time. Preserve both dtypes.
    tile = {xy_dims[0]: 90, xy_dims[1]: 1440}
    chunks = tuple(min(ds_out.sizes[d], tile.get(d, 1)) for d in ds_out[base_var].dims)
    encoding[base_var]["chunksizes"] = chunks
    encoding[o2.FLAG] = {"zlib": True, "complevel": 1, "dtype": "f4", "chunksizes": chunks}
if da_qc_mask is not None:
    encoding[qc_mask_var] = {
        "zlib": True,
        "complevel": 1,
        "dtype": "i1",
        "_FillValue": None,
    }

print(f"BASE VAR              : {base_var}")
print(f"ANOM VAR              : {anom_var}")
print(f"ANOMALY MODE          : {anomaly_mode}")
print(f"ANOMALY SCALE FACTOR  : {anomaly_scale_factor}")
print(f"COASTAL MASK FILE     : {coastal_mask_file or '<baseline finite mask>'}")
print(f"COASTAL MASK VAR      : {mask_var or '<none>'}")
print(f"COASTAL FILL ENABLED  : {coastal_fill}")
print(f"COASTAL FILL METHOD   : {coastal_fill_method}")
print(f"REQUIRE COMPLETE FILL : {coastal_fill_require_complete}")
print(f"BASELINE DOMAIN ADDED : {baseline_domain_extension_count}")
print(f"BASELINE CELLS FILLED : {baseline_fill_count}")
print(f"ANOMALY CELLS FILLED  : {coastal_fill_count}")
print(f"ANOMALY FORCE FILLED  : {coastal_force_fill_count}")
print(f"ANOMALY FALLBACK ZERO : {coastal_force_fallback_count}")
if oxygen:
    print(f"OXYGEN NO DONOR       : {oxygen_no_donor}")
print(f"FORCE FILL MAX WAVE   : {coastal_force_iterations}")
print(f"TOP ANOMALY FILLED    : {filled_top_anomaly_count}")
print(f"FIRST VALID INDEX     : {first_valid_index}")
print(f"TOP LEVELS FILLED     : {filled_top_count}")
print(f"QC CELLS KEPT MISSING : {qc_rejected_output_count}")
print(f"OUTPUT LOWER BOUND    : {output_lower_bound if output_lower_bound is not None else '<none>'}")
print(f"OUTPUT UPPER BOUND    : {output_upper_bound if output_upper_bound is not None else '<none>'}")
print(f"OUTPUT BELOW CLIPPED  : {bounded_below_count}")
print(f"OUTPUT ABOVE CLIPPED  : {bounded_above_count}")

if write_native:
    if output_time_start:
        for name in ("time", "time_bnds"):
            encoding[name] = {"_FillValue": None}
    ds_out.to_netcdf(tmp_native, format="NETCDF4", encoding=encoding)

if write_filled_anom:
    filled_name = f"{anom_var}_filled"
    ds_filled = ds_anom.copy()
    if oxygen:
        ds_filled[o2.HISTORY + "_filled"] = (da_base.dims, da_history.values, da_anom.attrs.copy())
        ds_filled[filled_name] = (da_base.dims, da_anom_filled.values, da_anom.attrs.copy())
    else:
        ds_filled[filled_name] = da_anom_filled.rename(filled_name)
    if trace_sources:
        codes = xr.DataArray(origin, dims=trans_anom.dims).transpose(*da_base.dims)
        ds_filled["o2_change_source"] = (da_base.dims, codes.values, {
            "long_name": "Change source before final output top fill",
            "comment": "0-based donor level or -1 unsupported, -2 propagated, -3 original or dry, -4 local coastal fill",
        })
    ds_filled.to_netcdf(filled_anom_file, format="NETCDF4")

ds_base.close()
ds_anom.close()
if ds_mask is not None:
    ds_mask.close()
PY

if [[ -n "$ADD_MONTH$ADD_SEASON" ]]; then
  python3 - "$TMP_NATIVE" "$ANOMALY_FILE" <<'PY_ADD_PERIOD_TIME'
import sys
import netCDF4 as nc
import numpy as np
destination, source = sys.argv[1:]
with nc.Dataset(source) as src, nc.Dataset(destination, 'r+') as dst:
    for name in ('time', 'time_bnds'):
        reference = src.variables[name]
        for dim in reference.dimensions:
            if dim not in dst.dimensions:
                dst.createDimension(dim, len(src.dimensions[dim]))
        if name not in dst.variables:
            if reference.dtype.kind in 'iu' and np.any((reference[:] > 2**53) | (reference[:] < -2**53)):
                raise ValueError('Time coordinate exceeds the exact float64 integer range')
            dst.createVariable(name, 'f8', reference.dimensions)
        target = dst.variables[name]
        assert target.dimensions == reference.dimensions and target.shape == reference.shape
        if name == 'time' and 'bounds' in target.ncattrs():
            target.delncattr('bounds')
        target.setncatts({key: reference.getncattr(key) for key in reference.ncattrs() if key != '_FillValue'})
        target[:] = reference[:]
        np.testing.assert_array_equal(target[:], reference[:])
    dst.setncatts({key: src.getncattr(key) for key in src.ncattrs() if key.startswith('climatology_')})
PY_ADD_PERIOD_TIME
fi

if [[ "$WRITE_NATIVE_OUTPUT" == "yes" ]]; then
  echo "[STEP4] Writing native downscaled output"
  mv -f "${TMP_NATIVE}" "${NATIVE_FILE}"
  echo "[DONE ] ${NATIVE_FILE}"
fi

if [[ "$REGRID_OUTPUT" == "yes" ]]; then
  echo "[STEP5] Regridding final downscaled output"
  remap_preserving_qc_mask \
    "${NATIVE_FILE}" "${TMP_REGRID}" "${REGRID_METHOD}" \
    "${REGRID_GRIDFILE}" "${TMP_REGRID%.nc}.work" o2_fractional_applied
  mv -f "${TMP_REGRID}" "${REGRID_FILE}"
  echo "[DONE ] ${REGRID_FILE}"
fi

echo
echo "All baseline + anomaly processing with coastal fill completed for VAR=${VAR}"
