#!/usr/bin/env bash
# ==============================================================================
#  Build model-ensemble ocean downscaling products
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Read curated future NetCDF products from /home/SB5/ocean_downscaling_products
#    - Compute ensemble mean and sample standard deviation across model products
#      with CDO ensmean and ensstd1
#    - Write outputs back into the same curated future tree grammar:
#        future/ensemble/model_mean/<scenario>/<var>/<window>/<resolution>/
#        future/ensemble/model_sd/<scenario>/<var>/<window>/<resolution>/
#        future/ensemble/model_count/<scenario>/<var>/<window>/<resolution>/
#    - Exclude legacy CESM/RCP-era products by default
# ==============================================================================

set -euo pipefail
shopt -s nullglob

# ==============================================================================
# Climatology mode and optional oxygen period selection
# ==============================================================================
# Each invocation processes one mode. Period files live below the resolution.
CLIMATOLOGY_MODE="${CLIMATOLOGY_MODE:-whole}"
case "$CLIMATOLOGY_MODE" in
  whole)    periods=("") ;;
  monthly)  periods=({01..12}) ;;
  seasonal) periods=(DJF MAM JJA SON) ;;
  *) echo "ERROR: CLIMATOLOGY_MODE must be whole, monthly or seasonal" >&2; exit 1 ;;
esac

# OXYGEN_REBUILD_PERIOD selects one month (01-12) or season (DJF, MAM,
# JJA, SON) for the oxygen rebuild. An empty value keeps the full mode.
if [[ -n "${OXYGEN_REBUILD_PERIOD:-}" ]]; then
  if [[ "${VAR:-}" != o2 ||
        " ${periods[*]} " != *" $OXYGEN_REBUILD_PERIOD "* ||
        "$OXYGEN_REBUILD_PERIOD" == *[[:space:]]* ]]; then
    echo "ERROR: Invalid oxygen ensemble period for $CLIMATOLOGY_MODE" >&2
    exit 1
  fi
  periods=("$OXYGEN_REBUILD_PERIOD")
fi

# ==============================================================================
# Product paths, member selection and validation settings
# ==============================================================================
PRODUCT_ROOT="${PRODUCT_ROOT:-/home/SB5/ocean_downscaling_products}"
FUTURE_ROOT="${FUTURE_ROOT:-${PRODUCT_ROOT}/future}"
SCENARIO="${SCENARIO:-}"
VAR="${VAR:-}"
WINDOW="${WINDOW:-}"
RESOLUTION="${RESOLUTION:-}"
MODELS="${MODELS:-auto}"
EXCLUDE_MODELS="${EXCLUDE_MODELS:-cesm_f09_g16 legacy_downscaled_rcp85 ensemble}"
EXCLUDE_ENSEMBLE_MODELS_BY_VARIABLE="${EXCLUDE_ENSEMBLE_MODELS_BY_VARIABLE:-}"
MIN_MODELS="${MIN_MODELS:-2}"
OVERWRITE="${OVERWRITE:-no}"
FILE_INCLUDE_REGEX="${FILE_INCLUDE_REGEX:-}"
VALIDATE_INPUT_TIME="${VALIDATE_INPUT_TIME:-warn}"

if [[ -z "${SCENARIO}" || -z "${VAR}" || -z "${WINDOW}" || -z "${RESOLUTION}" ]]; then
  echo "ERROR: SCENARIO, VAR, WINDOW, and RESOLUTION must be set" >&2
  exit 1
fi

if [[ ! -d "${FUTURE_ROOT}" ]]; then
  echo "ERROR: FUTURE_ROOT does not exist: ${FUTURE_ROOT}" >&2
  exit 1
fi

if [[ "${OVERWRITE}" != "yes" && "${OVERWRITE}" != "no" ]]; then
  echo "ERROR: OVERWRITE must be yes or no" >&2
  exit 1
fi

if [[ "${VALIDATE_INPUT_TIME}" != "off" && "${VALIDATE_INPUT_TIME}" != "warn" && "${VALIDATE_INPUT_TIME}" != "fail" ]]; then
  echo "ERROR: VALIDATE_INPUT_TIME must be off, warn, or fail" >&2
  exit 1
fi

if ! [[ "${MIN_MODELS}" =~ ^[0-9]+$ ]] || [[ "${MIN_MODELS}" -eq 0 ]]; then
  echo "ERROR: MIN_MODELS must be a positive integer" >&2
  exit 1
fi

if ! command -v cdo >/dev/null 2>&1; then
  echo "ERROR: Required command not found in PATH: cdo" >&2
  exit 1
fi

contains_word() {
  local needle="$1"
  shift
  local candidate

  for candidate in "$@"; do
    [[ "${candidate}" == "${needle}" ]] && return 0
  done
  return 1
}

read -r -a MODEL_LIST <<< "${MODELS}"
read -r -a EXCLUDE_MODEL_LIST <<< "${EXCLUDE_MODELS}"
VARIABLE_EXCLUDE_RULES=()
if [[ -n "${EXCLUDE_ENSEMBLE_MODELS_BY_VARIABLE}" ]]; then
  read -r -a VARIABLE_EXCLUDE_RULES <<< "${EXCLUDE_ENSEMBLE_MODELS_BY_VARIABLE}"
fi

variable_specific_excluded_models() {
  local variable="$1"
  local rule rule_var rule_models

  if [[ -z "${EXCLUDE_ENSEMBLE_MODELS_BY_VARIABLE}" ]]; then
    return 0
  fi

  for rule in "${VARIABLE_EXCLUDE_RULES[@]}"; do
    [[ "${rule}" == *:* ]] || continue
    rule_var="${rule%%:*}"
    rule_models="${rule#*:}"
    [[ "${rule_var}" == "${variable}" ]] || continue
    echo "${rule_models//,/ }"
  done
}

VARIABLE_SPECIFIC_EXCLUDE_MODELS="$(variable_specific_excluded_models "${VAR}")"
VARIABLE_SPECIFIC_EXCLUDE_MODEL_LIST=()
if [[ -n "${VARIABLE_SPECIFIC_EXCLUDE_MODELS}" ]]; then
  read -r -a VARIABLE_SPECIFIC_EXCLUDE_MODEL_LIST <<< "${VARIABLE_SPECIFIC_EXCLUDE_MODELS}"
fi

# Isolate arrays and cache skips for each month/season. A failed build stops the batch.
build_period() (
period="$1"
period_dir=""
period_tag=""
case "$CLIMATOLOGY_MODE" in
  monthly)  period_dir=/monthly;  period_tag="_month_${period}" ;;
  seasonal) period_dir=/seasonal; period_tag="_season_${period}" ;;
esac
declare -a INPUT_FILES=()
declare -a SOURCE_LABELS=()

while IFS= read -r model_dir; do
  model="$(basename "${model_dir}")"

  contains_word "${model}" "${EXCLUDE_MODEL_LIST[@]}" && continue
  if [[ -n "${VARIABLE_SPECIFIC_EXCLUDE_MODELS}" ]] && contains_word "${model}" "${VARIABLE_SPECIFIC_EXCLUDE_MODEL_LIST[@]}"; then
    continue
  fi
  if [[ "${MODELS}" != "auto" ]] && ! contains_word "${model}" "${MODEL_LIST[@]}"; then
    continue
  fi

  while IFS= read -r realization_dir; do
    realization="$(basename "${realization_dir}")"
    product_dir="${realization_dir}/${SCENARIO}/${VAR}/${WINDOW}/${RESOLUTION}${period_dir}"
    [[ -d "${product_dir}" ]] || continue

    declare -a matches=()
    for match in "$product_dir"/*.nc; do
      [[ -f "$match" ]] || continue
      if [[ -n "$period_tag" && "${match##*/}" != *"${period_tag}_"* ]]; then
        continue
      fi
      relative="${match#"$PRODUCT_ROOT"/}"
      if [[ -z "$FILE_INCLUDE_REGEX" || "$relative" =~ $FILE_INCLUDE_REGEX ]]; then
        matches+=("$match")
      fi
    done

    if (( ${#matches[@]} == 0 )); then
      continue
    fi
    if (( ${#matches[@]} > 1 )); then
      echo "ERROR: Multiple NetCDF files found for one model product; set FILE_INCLUDE_REGEX to disambiguate: ${product_dir}" >&2
      printf '  %s\n' "${matches[@]}" >&2
      exit 1
    fi

    INPUT_FILES+=("${matches[0]}")
    SOURCE_LABELS+=("${model}:${realization}")
  done < <(find "${model_dir}" -mindepth 1 -maxdepth 1 -type d | sort)
done < <(find "${FUTURE_ROOT}" -mindepth 1 -maxdepth 1 -type d | sort)

if (( ${#INPUT_FILES[@]} < MIN_MODELS )); then
  echo "ERROR: Need at least ${MIN_MODELS} model products for ensemble, found ${#INPUT_FILES[@]} for SCENARIO=${SCENARIO} VAR=${VAR} WINDOW=${WINDOW} RESOLUTION=${RESOLUTION} PERIOD=${period_tag:-whole}" >&2
  exit 1
fi

mean_dir="${FUTURE_ROOT}/ensemble/model_mean/${SCENARIO}/${VAR}/${WINDOW}/${RESOLUTION}${period_dir}"
sd_dir="${FUTURE_ROOT}/ensemble/model_sd/${SCENARIO}/${VAR}/${WINDOW}/${RESOLUTION}${period_dir}"
count_dir="${FUTURE_ROOT}/ensemble/model_count/${SCENARIO}/${VAR}/${WINDOW}/${RESOLUTION}${period_dir}"
mean_out="${mean_dir}/ocean_downscaling_ensemble_model_mean_${VAR}_${SCENARIO}${period_tag}_${WINDOW}_${RESOLUTION}.nc"
sd_out="${sd_dir}/ocean_downscaling_ensemble_model_sd_${VAR}_${SCENARIO}${period_tag}_${WINDOW}_${RESOLUTION}.nc"
count_out="${count_dir}/ocean_downscaling_ensemble_model_count_${VAR}_${SCENARIO}${period_tag}_${WINDOW}_${RESOLUTION}.nc"

mkdir -p "${mean_dir}" "${sd_dir}" "${count_dir}"

cached=()
if [[ "$OVERWRITE" != yes ]]; then
  if [[ -f "$mean_out" && -f "$sd_out" && -f "$count_out" ]]; then
    cached=("$mean_out" "$sd_out" "$count_out")
  elif [[ -f "$mean_out" || -f "$sd_out" || -f "$count_out" ]]; then
    echo "ERROR: Partial ensemble outputs already exist with OVERWRITE=no; rerun with OVERWRITE=yes to refresh: $mean_out" >&2
    exit 1
  fi
fi

# Period identity is mandatory even when the optional whole-window year check is off.
python3 - "$VAR" "$WINDOW" "$VALIDATE_INPUT_TIME" "$CLIMATOLOGY_MODE" "$period" \
  "${#INPUT_FILES[@]}" "${INPUT_FILES[@]}" "${cached[@]}" <<'PY_CHECK'
import calendar
import datetime as dt
import sys

import netCDF4 as nc
import numpy as np

variable, window, validation, mode, period, size = sys.argv[1:7]
first, last = map(int, window.split("-"))
years = last - first + 1
seasons = {"DJF": (12, 2), "MAM": (3, 5), "JJA": (6, 8), "SON": (9, 11)}
if period:
    monthly = mode == "monthly"
    m1, m2 = (int(period), int(period)) if monthly else seasons[period]
    start = dt.datetime(first - (period == "DJF"), m1, 1)
    end = dt.datetime(last, m2, calendar.monthrange(last, m2)[1])
    mid = start + dt.timedelta(days=(end - start).days // 2)
    expected = dict(climatology_product_type=mode)
    if monthly:
        expected["climatology_month"] = int(period)
    else:
        expected.update(climatology_season=period, climatology_season_years=years)
    expected.update(climatology_window_start=start.date().isoformat(),
                    climatology_window_end=end.date().isoformat(),
                    climatology_selected_timesteps=years if monthly else 3 * years)


def check_period(ds, path):
    for key, value in expected.items():
        if str(getattr(ds, key, "")) != str(value):
            raise ValueError(f"{path}: expected {key}={value}")
    other = "climatology_season" if monthly else "climatology_month"
    if other in ds.ncattrs():
        raise ValueError(f"{path}: conflicting {other}")
    if "time" not in ds.variables or "time_bnds" not in ds.variables:
        raise ValueError(f"{path}: missing time or time_bnds")
    t, b = ds["time"], ds["time_bnds"]
    if (t.dimensions != ("time",) or t.shape != (1,) or
            b.dimensions != ("time", "bnds") or b.shape != (1, 2) or
            getattr(t, "climatology", "") != "time_bnds" or "bounds" in t.ncattrs() or
            t.units != b.units or t.calendar != b.calendar or t.calendar != "proleptic_gregorian"):
        raise ValueError(f"{path}: invalid {mode} climatology time encoding")
    actual = np.ma.concatenate([b[:].ravel(), t[:]])
    dates = nc.date2num([start, end, mid], t.units, t.calendar)
    if np.ma.is_masked(actual) or not np.allclose(actual, dates, rtol=0, atol=1e-8):
        raise ValueError(f"{path}: time or time_bnds mismatch for {period}")


def check_years(ds):
    if "time" not in ds.variables:
        return "missing time coordinate"
    for key in ("time", "time_bnds"):
        if key not in ds.variables:
            continue
        coord = ds[key]
        units = getattr(coord, "units", "")
        if "since" not in units:
            continue
        dates = nc.num2date(coord[:].ravel(), units, getattr(coord, "calendar", "standard"))
        values = [v.year for v in dates if not np.ma.is_masked(v)]
        if values and (min(values) < first or max(values) > last or
                       (key == "time_bnds" and (min(values), max(values)) != (first, last))):
            return f"{key} years {min(values)}-{max(values)} do not match {window}"


members = sys.argv[7:7 + int(size)]
cached_outputs = sys.argv[7 + int(size):]
inputs = [(path, variable, False) for path in members]
inputs.extend((path, name, True) for path, name in zip(cached_outputs, (variable, variable, "model_count")))
for path, name, cached in inputs:
    with nc.Dataset(path) as ds:
        field = ds[name]
        if variable == "o2":
            if not cached and (getattr(field, "oxygen_transfer_method", "") != "limited_fractional_decline"
                               or "o2_fractional_applied" not in ds.variables):
                raise ValueError(f"Expected a corrected oxygen member, found {path}")
            if getattr(field, "oxygen_ensemble_support", "") != "exclude_missing_change":
                if cached:
                    raise ValueError(f"Existing ensemble predates missing-change exclusion: {path}")
                raise ValueError(f"Rebuild oxygen member with missing-change exclusion: {path}")
        if period:
            if "time" not in field.dimensions:
                raise ValueError(f"{path}: expected a time dimension on {name}")
            if not monthly and "climatology_weighting" not in expected:
                expected["climatology_weighting"] = getattr(ds, "climatology_weighting", "")
                if not expected["climatology_weighting"]:
                    raise ValueError(f"{path}: missing seasonal weighting")
            check_period(ds, path)
            if cached and any(k.startswith("climatology_bnds") for k in ds.variables):
                raise ValueError(f"{path}: detached climatology bounds")
        elif (getattr(ds, "climatology_product_type", "") in ("monthly", "seasonal")
              or "climatology_month" in ds.ncattrs() or "climatology_season" in ds.ncattrs()):
            raise ValueError(f"{path}: cannot use a period product in whole mode")
        elif not cached and validation != "off":
            issue = check_years(ds)
            if issue:
                print(f"[TIME-WARN] {path}: {issue}", file=sys.stderr)
                if validation == "fail":
                    raise SystemExit(2)
PY_CHECK

if (( ${#cached[@]} )); then
  echo "[SKIP] Ensemble outputs exist (OVERWRITE=no): $mean_out, $sd_out, and $count_out"
  exit 0
fi

# A failed CDO or metadata step must not leave a reusable set of raw outputs.
mean_final="$mean_out"
sd_final="$sd_out"
count_final="$count_out"
work="$(mktemp -d "$mean_dir/.ensemble.XXXXXXXX")"
mean_out="$work/mean.nc"
sd_out="$work/sd.nc"
count_out="$work/count.nc"
trap 'rm -f "$mean_out" "$sd_out" "$count_out"; rmdir "$work"' EXIT

echo "[START] SCENARIO=${SCENARIO} VAR=${VAR} WINDOW=${WINDOW} RESOLUTION=${RESOLUTION} PERIOD=${period_tag:-whole}"
echo "[INFO ] Ensemble members (${#INPUT_FILES[@]}): ${SOURCE_LABELS[*]}"
if [[ -n "${VARIABLE_SPECIFIC_EXCLUDE_MODELS}" ]]; then
  echo "[INFO ] Variable-specific excluded models for ${VAR}: ${VARIABLE_SPECIFIC_EXCLUDE_MODELS}"
fi

QC_MASK_NAME="${VAR}_log_ratio_qc_valid"
declare -a STAT_INPUTS=()
for input_file in "${INPUT_FILES[@]}"; do
  if [[ "$VAR" == o2 ]]; then
    # Per-model fractional flags are not scientific ensemble variables.
    STAT_INPUTS+=("-selname,o2" "${input_file}")
  elif cdo -s showname "${input_file}" | tr ' ' '\n' | grep -Fxq "${QC_MASK_NAME}"; then
    # The per-model QC mask is provenance for rejected cells, not a scientific
    # ensemble variable. The separate model_count product records its effect.
    STAT_INPUTS+=("-delname,${QC_MASK_NAME}" "${input_file}")
  else
    STAT_INPUTS+=("${input_file}")
  fi
done

cdo -O ensmean "${STAT_INPUTS[@]}" "${mean_out}"
cdo -O ensstd1 "${STAT_INPUTS[@]}" "${sd_out}"

# Convert each member to 1 where VAR is valid and 0 where it is missing, then
# sum those flags. CDO evaluates the member expressions as input streams, so no
# full-size intermediate files are written.
declare -a COUNT_INPUTS=()
for input_file in "${INPUT_FILES[@]}"; do
  COUNT_INPUTS+=("-expr,model_count=isMissval(${VAR})?0:1" "${input_file}")
done
cdo -O enssum "${COUNT_INPUTS[@]}" "${count_out}"

python3 - "$WINDOW" "$VAR" "$period" "${#INPUT_FILES[@]}" "${INPUT_FILES[0]}" \
  "$mean_out" "$sd_out" "$count_out" <<'PY_FINALIZE'
import datetime as dt
import sys

import numpy as np
import xarray as xr

window, variable, period, size, source_path, mean, sd, count = sys.argv[1:]
outputs = [(mean, variable, 1), (sd, variable, 2), (count, "model_count", 0)]
with xr.open_dataset(source_path, decode_times=False) as source:
    source_variable_attrs = dict(source[variable].attrs)
    if period:
        # The preflight checked all members against the same dates and labels.
        metadata = {k: v for k, v in source.attrs.items() if k.startswith("climatology_")}
        time = source.time.values
        bounds = source.time_bnds.values
        encoding = {k: source.time.attrs[k] for k in ("units", "calendar")}
    else:
        first, last = map(int, window.split("-"))
        start, end = dt.date(first, 1, 1), dt.date(last, 12, 31)
        metadata = dict(climatology_window_start=start.isoformat(), climatology_window_end=end.isoformat())
        encoding = dict(units=f"days since {start} 00:00:00", calendar="proleptic_gregorian")
        days = (end - start).days
        time, bounds = [days // 2], [[0, days]]

for path, output_variable, minimum_models in outputs:
    with xr.open_dataset(path, decode_times=False) as ds:
        # CDO may rename bounds to climatology_bnds and leave them detached.
        stale = [k for k in ds.variables if k in ("time_bnds", "time_bounds")
                 or k.startswith(("climatology_bnds", "time_bnds_"))]
        out = ds.drop_vars(stale).load()
    if output_variable == variable:
        out[variable].attrs = {**source_variable_attrs, **out[variable].attrs}
    else:
        out[output_variable].attrs.update({
            "long_name": f"Number of valid model contributions for {variable}",
            "units": "1", "valid_min": 0, "valid_max": int(size),
        })
    if variable == "o2":
        out[output_variable].attrs["oxygen_ensemble_support"] = "exclude_missing_change"
        out[output_variable].attrs["minimum_contributing_models"] = minimum_models

    if "time" not in out.dims:
        out = out.expand_dims(time=time)
    elif out.sizes["time"] != 1:
        raise ValueError(f"Expected singleton climatology time in {path}")
    out = out.assign_coords(time=("time", np.asarray(time, dtype="f8")))
    out.time.attrs = dict(encoding, standard_name="time", long_name="climatology time",
                          axis="T", climatology="time_bnds")
    out["time_bnds"] = (("time", "bnds"), np.asarray(bounds, dtype="f8"), encoding)
    out.attrs = {k: v for k, v in out.attrs.items() if not k.startswith("climatology_")}
    out.attrs.update(metadata)
    out.attrs["climatology_time_policy"] = (
        "time is the midpoint of time_bnds, the first and last contributing climatology dates"
    )
    out.to_netcdf(path, format="NETCDF4",
                  encoding={k: {"_FillValue": None} for k in ("time", "time_bnds")})
PY_FINALIZE

if command -v ncatted >/dev/null 2>&1; then
  members_text="${SOURCE_LABELS[*]}"
  source_files_text="${INPUT_FILES[*]}"
  excluded_text="${EXCLUDE_MODEL_LIST[*]}"
  variable_excluded_text="${VARIABLE_SPECIFIC_EXCLUDE_MODELS}"

  ncatted -O \
    -a title,global,o,c,"Ocean downscaling model ensemble product" \
    -a product_statistic,global,o,c,"model_mean" \
    -a ensemble_axis,global,o,c,"model" \
    -a ensemble_scenario,global,o,c,"${SCENARIO}" \
    -a ensemble_variable,global,o,c,"${VAR}" \
    -a ensemble_window,global,o,c,"${WINDOW}" \
    -a ensemble_resolution,global,o,c,"${RESOLUTION}" \
    -a n_ensemble_members,global,o,c,"${#INPUT_FILES[@]}" \
    -a ensemble_members,global,o,c,"${members_text}" \
    -a excluded_models,global,o,c,"${excluded_text}" \
    -a variable_specific_excluded_models,global,o,c,"${variable_excluded_text}" \
    -a exclude_ensemble_models_by_variable,global,o,c,"${EXCLUDE_ENSEMBLE_MODELS_BY_VARIABLE}" \
    -a source_product_root,global,o,c,"${PRODUCT_ROOT}" \
    -a source_files,global,o,c,"${source_files_text}" \
    -a description,global,o,c,"Mean across available model products for this scenario, variable, window, and resolution." \
    "${mean_out}"

  ncatted -O \
    -a title,global,o,c,"Ocean downscaling model ensemble product" \
    -a product_statistic,global,o,c,"model_standard_deviation" \
    -a standard_deviation_method,global,o,c,"CDO ensstd1; sample standard deviation normalized by n-1" \
    -a ensemble_axis,global,o,c,"model" \
    -a ensemble_scenario,global,o,c,"${SCENARIO}" \
    -a ensemble_variable,global,o,c,"${VAR}" \
    -a ensemble_window,global,o,c,"${WINDOW}" \
    -a ensemble_resolution,global,o,c,"${RESOLUTION}" \
    -a n_ensemble_members,global,o,c,"${#INPUT_FILES[@]}" \
    -a ensemble_members,global,o,c,"${members_text}" \
    -a excluded_models,global,o,c,"${excluded_text}" \
    -a variable_specific_excluded_models,global,o,c,"${variable_excluded_text}" \
    -a exclude_ensemble_models_by_variable,global,o,c,"${EXCLUDE_ENSEMBLE_MODELS_BY_VARIABLE}" \
    -a source_product_root,global,o,c,"${PRODUCT_ROOT}" \
    -a source_files,global,o,c,"${source_files_text}" \
    -a description,global,o,c,"Sample standard deviation across available model products for this scenario, variable, window, and resolution." \
    "${sd_out}"

  ncatted -O \
    -a title,global,o,c,"Ocean downscaling model ensemble valid-member count" \
    -a product_statistic,global,o,c,"model_count" \
    -a ensemble_axis,global,o,c,"model" \
    -a ensemble_scenario,global,o,c,"${SCENARIO}" \
    -a ensemble_variable,global,o,c,"${VAR}" \
    -a ensemble_window,global,o,c,"${WINDOW}" \
    -a ensemble_resolution,global,o,c,"${RESOLUTION}" \
    -a n_ensemble_members,global,o,c,"${#INPUT_FILES[@]}" \
    -a ensemble_members,global,o,c,"${members_text}" \
    -a excluded_models,global,o,c,"${excluded_text}" \
    -a variable_specific_excluded_models,global,o,c,"${variable_excluded_text}" \
    -a exclude_ensemble_models_by_variable,global,o,c,"${EXCLUDE_ENSEMBLE_MODELS_BY_VARIABLE}" \
    -a source_product_root,global,o,c,"${PRODUCT_ROOT}" \
    -a source_files,global,o,c,"${source_files_text}" \
    -a description,global,o,c,"Count of non-missing model values contributing at each cell." \
    "${count_out}"
else
  echo "[WARN] ncatted not found; skipping ensemble metadata annotation" >&2
fi

mv -f "$mean_out" "$mean_final"
mv -f "$sd_out" "$sd_final"
mv -f "$count_out" "$count_final"

echo "[WRITE] mean=${mean_final}"
echo "[WRITE] sd=${sd_final}"
echo "[WRITE] count=${count_final}"

)

for period in "${periods[@]}"; do
  build_period "$period"
done
