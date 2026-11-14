#!/usr/bin/env bash
# ==============================================================================
#  IPCC ESGF runner for generic delta builder from climatology files
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
# ==============================================================================

set -euo pipefail

# ==============================================================================
# Runner: submit delta jobs for selected variable(s) using the generic delta
# builder from climatology files.
#
# Notes:
#   - This runner computes:
#       * each discovered SSP future window minus historical 2006-2014
#   - The delta core can optionally regrid. This runner enables regridding
#     onto the target anomaly grid used by each trusted-baseline family:
#       * GLORYS-target variables -> 0.05 degree GLORYS grid, matching the CESM
#         to GLORYS workflow behavior.
#       * hindcast-target variables -> 0.25 degree hindcast grid, then the add
#         step remaps those anomalies onto the 0.05 degree coastal hindcast
#         baseline.
#   - Variables without a trusted-baseline target stop at delta_windows/ and are
#     diagnostic-only until a downstream trusted-baseline target is configured.
#   - Expected climatology layout:
#       /home/SB5/ipcc_esgf/monthly_1deg/<model>/<member>/historical/<var>/clim_windows/*.nc
#       /home/SB5/ipcc_esgf/monthly_1deg/<model>/<member>/<ssp-scenario>/<var>/clim_windows/*.nc
# ==============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CORE_SCRIPT="${SCRIPT_DIR}/../../core/delta_from_climatologies.slurm.sh"
DISCOVERY_LIB="${SCRIPT_DIR}/../../lib/ipcc_esgf_discovery.sh"

# shellcheck source=../../lib/ipcc_esgf_discovery.sh
source "${DISCOVERY_LIB}"

# ------------------------------------------------------------------------------
# Control variables here, one at a time if preferred
# ------------------------------------------------------------------------------
VARS_DEFAULT=(
  thetao
  so
  ph
  o2
  chl
  uo
  vo
  zooc
  zos
  mlotst
  siconc
)
read -r -a VARS <<< "${VARS:-${VARS_DEFAULT[*]}}"
read -r -a NO_REGRID_DELTA_VARS <<< "${NO_REGRID_DELTA_VARS:-}"
read -r -a GLORYS_BASELINE_VAR_LIST <<< "${GLORYS_BASELINE_VARS:-thetao so uo vo zos mlotst siconc}"
read -r -a HINDCAST_BASELINE_VAR_LIST <<< "${HINDCAST_BASELINE_VARS:-chl o2 ph}"
read -r -a MODELS <<< "${MODELS:-}"
read -r -a SCENARIOS <<< "${SCENARIOS:-}"
read -r -a WINDOWS <<< "${WINDOWS:-}"
DELTA_MODE="${DELTA_MODE:-additive}"
DELTA_MODE_SPEC="${DELTA_MODE_SPEC:-chl=log_ratio}"
LOG_RATIO_FLOOR="${LOG_RATIO_FLOOR:-0}"
LOG_RATIO_FLOOR_SPEC="${LOG_RATIO_FLOOR_SPEC:-chl=1e-12}"
LOG_RATIO_INVALID_POLICY="${LOG_RATIO_INVALID_POLICY:-missing}"
LOG_RATIO_INVALID_POLICY_SPEC="${LOG_RATIO_INVALID_POLICY_SPEC:-chl=no_change}"
LOG_RATIO_MIN_FACTOR="${LOG_RATIO_MIN_FACTOR:-0}"
LOG_RATIO_MIN_FACTOR_SPEC="${LOG_RATIO_MIN_FACTOR_SPEC:-chl=0.01}"
LOG_RATIO_MAX_FACTOR="${LOG_RATIO_MAX_FACTOR:-inf}"
LOG_RATIO_MAX_FACTOR_SPEC="${LOG_RATIO_MAX_FACTOR_SPEC:-chl=100}"
EXCLUDE_NODES="${EXCLUDE_NODES:-}"
CLIMATOLOGY_MODE="${CLIMATOLOGY_MODE:-whole}"
DELTA_SCRATCH_ROOT="${DELTA_SCRATCH_ROOT:-}"
case "$CLIMATOLOGY_MODE" in
  whole) CLIM_STAGE=clim_windows; DELTA_STAGE=delta_windows ;;
  monthly) CLIM_STAGE=clim_monthly; DELTA_STAGE=delta_monthly; period_field=month ;;
  seasonal) CLIM_STAGE=clim_seasonal; DELTA_STAGE=delta_seasonal; period_field=season ;;
  *) echo "ERROR: Delta CLIMATOLOGY_MODE must be whole, monthly or seasonal" >&2; exit 1 ;;
esac
if [[ "$CLIMATOLOGY_MODE" != whole && -z "$DELTA_SCRATCH_ROOT" ]]; then
  echo "ERROR: ${CLIMATOLOGY_MODE^} deltas require DELTA_SCRATCH_ROOT" >&2
  exit 1
fi

contains_filter_value() {
  local value="$1"
  shift

  if (( $# == 0 )); then
    return 0
  fi

  local allowed
  for allowed in "$@"; do
    if [[ "$value" == "$allowed" ]]; then
      return 0
    fi
  done

  return 1
}

make_sbatch_extra_args() {
  if [[ -n "$EXCLUDE_NODES" ]]; then
    printf '%s\n' "--exclude=${EXCLUDE_NODES}"
  fi
}

delta_mode_for_var() {
  local var="$1"
  local item key value

  for item in ${DELTA_MODE_SPEC}; do
    key="${item%%=*}"
    value="${item#*=}"
    if [[ "$key" == "$var" ]]; then
      printf '%s\n' "$value"
      return 0
    fi
  done

  printf '%s\n' "$DELTA_MODE"
}

spec_value_for_var() {
  local var="$1"
  local default_value="$2"
  local spec="$3"
  local item key value

  for item in ${spec}; do
    key="${item%%=*}"
    value="${item#*=}"
    if [[ "$key" == "$var" ]]; then
      printf '%s\n' "$value"
      return 0
    fi
  done

  printf '%s\n' "$default_value"
}

# ------------------------------------------------------------------------------
# Dataset-specific settings
# ------------------------------------------------------------------------------
DATASET_LABEL="ipcc_esgf"
IPCC_ESGF_ROOT="${IPCC_ESGF_ROOT:-/home/SB5/ipcc_esgf}"
ROOT="${ROOT:-${IPCC_ESGF_ROOT}/monthly_1deg}"
GLORYS_ROOT="${GLORYS_ROOT:-/home/SB5/reanalysis/glorys12v1/monthly_0p05}"
HINDCAST_0P25_ROOT="${HINDCAST_0P25_ROOT:-/home/SB5/reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p25}"
GLORYS_GRIDFILE="${GLORYS_GRIDFILE:-${GLORYS_ROOT}/grid_0p05_global.txt}"
HINDCAST_GRIDFILE="${HINDCAST_GRIDFILE:-${REGRID_GRIDFILE:-${HINDCAST_0P25_ROOT}/grid_0p25_global.txt}}"
BASELINE_TAG="2006-2014"
FUTURE_TAGS=(
  2030-2040
  2050-2060
  2090-2100
)
HISTORICAL_SCENARIO="${HISTORICAL_SCENARIO:-historical}"
MEMBER="${MEMBER:-auto}"

mkdir -p /home/sandbox-sparc/cesmle-ocn-fetch/logs

target_family_for_var() {
  local var="$1"
  local candidate

  for candidate in ${NO_REGRID_DELTA_VARS[@]+"${NO_REGRID_DELTA_VARS[@]}"}; do
    if [[ "$var" == "$candidate" ]]; then
      printf '%s\n' "none"
      return 0
    fi
  done

  for candidate in "${GLORYS_BASELINE_VAR_LIST[@]}"; do
    if [[ "$var" == "$candidate" ]]; then
      printf '%s\n' "glorys"
      return 0
    fi
  done

  for candidate in "${HINDCAST_BASELINE_VAR_LIST[@]}"; do
    if [[ "$var" == "$candidate" ]]; then
      printf '%s\n' "hindcast"
      return 0
    fi
  done

  printf '%s\n' "none"
}

echo "Submitting IPCC/ESGF delta jobs with generic worker:"
mapfile -t FUTURE_GROUPS < <(ipcc_esgf_discover_monthly_groups_any_layout "${ROOT}" "$CLIM_STAGE" "${MODELS[*]}" "${SCENARIOS[*]}" "${VARS[*]}" "$MEMBER" | awk -F '\t' '$3 ~ /^ssp[0-9][0-9][0-9]$/' | sort -u)

if (( ${#FUTURE_GROUPS[@]} == 0 )); then
  echo "ERROR: No future scenario climatology groups discovered under: ${ROOT}"
  exit 1
fi

if [[ "$CLIMATOLOGY_MODE" != whole ]]; then
  # Check the complete requested batch before submitting any jobs. A missing
  # historical period must not silently become a partial production submission.
  DELTA_GROUPS="$(printf '%s\n' "${FUTURE_GROUPS[@]}")" \
  DELTA_ROOT="$ROOT" DELTA_MODELS="${MODELS[*]}" DELTA_VARS="${VARS[*]}" \
  DELTA_WINDOWS="${WINDOWS[*]:-${FUTURE_TAGS[*]}}" \
  DELTA_HISTORICAL="$HISTORICAL_SCENARIO" DELTA_BASELINE="$BASELINE_TAG" \
  python3 - "$CLIMATOLOGY_MODE" "$CLIM_STAGE" "$period_field" <<'PY_DELTA_PREFLIGHT'
import os
import sys
from pathlib import Path

mode, stage, field = sys.argv[1:]
tokens = [f'{month:02d}' for month in range(1, 13)] if mode == 'monthly' else ('DJF', 'MAM', 'JJA', 'SON')
root = Path(os.environ['DELTA_ROOT'])
groups = [row.split('\t') for row in os.environ['DELTA_GROUPS'].splitlines()]
models = os.environ['DELTA_MODELS'].split()
variables = os.environ['DELTA_VARS'].split()
windows = os.environ['DELTA_WINDOWS'].split()
if not set(windows) <= {'2030-2040', '2050-2060', '2090-2100'}:
    raise SystemExit(f'ERROR: Unsupported {mode} delta WINDOWS')
for model in models:
    for variable in variables:
        if not any(row[0] == model and row[3] == variable for row in groups):
            raise SystemExit(f'ERROR: Missing future {mode} group: {model} {variable}')
for model, member, scenario, variable in groups:
    for experiment, tags in ((os.environ['DELTA_HISTORICAL'], [os.environ['DELTA_BASELINE']]),
                             (scenario, windows)):
        candidates = [root/model/member/experiment/variable/stage,
                      root/model/experiment/variable/stage]
        directory = next((p for p in candidates if p.is_dir()), None)
        if directory is None:
            raise SystemExit(f'ERROR: Missing {mode} directory: {candidates[0]}')
        for tag in tags:
            for token in tokens:
                path = directory/f'ipcc_esgf_{model}_{experiment}_{member}_{variable}_clim_{field}_{token}_{tag}.nc'
                if not path.is_file():
                    raise SystemExit(f'ERROR: Missing {mode} delta input: {path}')
print(f'{mode.upper()} DELTA INPUT COVERAGE: PASS', flush=True)
PY_DELTA_PREFLIGHT
fi

for group in "${FUTURE_GROUPS[@]}"; do
  IFS=$'\t' read -r model member scen v <<< "$group"

  if [[ ! " ${VARS[*]} " == *" ${v} "* ]]; then
    continue
  fi

  if ! contains_filter_value "$model" ${MODELS[@]+"${MODELS[@]}"}; then
    continue
  fi

  if ! contains_filter_value "$scen" ${SCENARIOS[@]+"${SCENARIOS[@]}"}; then
    continue
  fi

  if [[ "${MEMBER}" != "auto" && "${member}" != "${MEMBER}" ]]; then
    continue
  fi

  if ! HIST_DIR="$(ipcc_esgf_monthly_stage_dir_for_group "$ROOT" "$model" "$member" "$HISTORICAL_SCENARIO" "$v" "$CLIM_STAGE")"; then
    if [[ "$CLIMATOLOGY_MODE" != whole ]]; then
      echo "ERROR: Missing historical ${CLIMATOLOGY_MODE} climatologies: $model $member $v" >&2
      exit 1
    fi
    echo "WARN: Historical climatology directory not found, skipping MODEL=${model} MEMBER=${member} VAR=${v}"
    continue
  fi

  if ! SSP_DIR="$(ipcc_esgf_monthly_stage_dir_for_group "$ROOT" "$model" "$member" "$scen" "$v" "$CLIM_STAGE")"; then
    echo "WARN: SSP climatology directory not found, skipping MODEL=${model} MEMBER=${member} SCENARIO=${scen} VAR=${v}"
    continue
  fi

  VAR_DIR="$(ipcc_esgf_monthly_var_dir_for_group "$ROOT" "$model" "$member" "$scen" "$v")"
  OUT_DIR="${VAR_DIR}/${DELTA_STAGE}"
  TMP_DIR="${VAR_DIR}/tmp_delta"
  target_family="$(target_family_for_var "$v")"
  regrid_delta="no"
  regrid_out_dir=""
  gridfile=""
  method=""
  regrid_suffix=""

  case "$target_family" in
    glorys)
      regrid_delta="yes"
      regrid_out_dir="${VAR_DIR}/${DELTA_STAGE}_0p05"
      gridfile="$GLORYS_GRIDFILE"
      method="remapbil"
      regrid_suffix="grid_0p05_global"
      ;;
    hindcast)
      regrid_delta="yes"
      regrid_out_dir="${VAR_DIR}/${DELTA_STAGE}_0p25"
      gridfile="$HINDCAST_GRIDFILE"
      method="remapdis"
      regrid_suffix="grid_0p25_global"
      ;;
    none)
      ;;
    *)
      echo "ERROR: Unknown target family for VAR=${v}: ${target_family}" >&2
      exit 1
      ;;
  esac

  if [[ "$regrid_delta" == "yes" && ! -f "$gridfile" ]]; then
    echo "ERROR: Grid file not found for VAR=${v} TARGET=${target_family}: $gridfile"
    exit 1
  fi

  hist_member="$(ipcc_esgf_resolve_product_member "$HIST_DIR" "$model" "$HISTORICAL_SCENARIO" "$v" "*.nc")" || {
    status=$?
    [[ "$status" -eq 2 ]] && continue
    exit "$status"
  }
  fut_member="$(ipcc_esgf_resolve_product_member "$SSP_DIR" "$model" "$scen" "$v" "*.nc")" || {
    status=$?
    [[ "$status" -eq 2 ]] && continue
    exit "$status"
  }

  if [[ "$hist_member" != "$fut_member" ]]; then
    echo "ERROR: Historical/future member mismatch for MODEL=${model} VAR=${v}: historical=${hist_member}, ${scen}=${fut_member}" >&2
    exit 1
  fi

  member="$hist_member"
  BASELINE_FILE="${HIST_DIR}/${DATASET_LABEL}_${model}_${HISTORICAL_SCENARIO}_${member}_${v}_clim_${BASELINE_TAG}.nc"
  if [[ "$CLIMATOLOGY_MODE" != whole ]]; then
    BASELINE_FILE="${HIST_DIR}/${DATASET_LABEL}_${model}_${HISTORICAL_SCENARIO}_${member}_${v}_clim_${period_field}_{${period_field}}_${BASELINE_TAG}.nc"
  fi
  DELTA_PREFIX="${DATASET_LABEL}_${model}_${scen}_${member}_${v}"
  delta_mode="$(delta_mode_for_var "$v")"
  log_ratio_floor="$(spec_value_for_var "$v" "$LOG_RATIO_FLOOR" "$LOG_RATIO_FLOOR_SPEC")"
  log_ratio_invalid_policy="$(spec_value_for_var "$v" "$LOG_RATIO_INVALID_POLICY" "$LOG_RATIO_INVALID_POLICY_SPEC")"
  log_ratio_min_factor="$(spec_value_for_var "$v" "$LOG_RATIO_MIN_FACTOR" "$LOG_RATIO_MIN_FACTOR_SPEC")"
  log_ratio_max_factor="$(spec_value_for_var "$v" "$LOG_RATIO_MAX_FACTOR" "$LOG_RATIO_MAX_FACTOR_SPEC")"
  mapfile -t sbatch_extra_args < <(make_sbatch_extra_args)

  if [[ "$CLIMATOLOGY_MODE" == whole && ! -f "$BASELINE_FILE" ]]; then
    echo "WARN: Missing baseline climatology for VAR=${v}: ${BASELINE_FILE}"
    continue
  fi

  for future_tag in "${FUTURE_TAGS[@]}"; do
    if ! contains_filter_value "$future_tag" ${WINDOWS[@]+"${WINDOWS[@]}"}; then
      continue
    fi

    future_file="${SSP_DIR}/${DATASET_LABEL}_${model}_${scen}_${member}_${v}_clim_${future_tag}.nc"
    if [[ "$CLIMATOLOGY_MODE" != whole ]]; then
      future_file="${SSP_DIR}/${DATASET_LABEL}_${model}_${scen}_${member}_${v}_clim_${period_field}_{${period_field}}_${future_tag}.nc"
    fi
    if [[ "$CLIMATOLOGY_MODE" != whole || -f "$future_file" ]]; then
      jid=$(DATASET_LABEL="${DATASET_LABEL}_${model}_${scen}_${member}" \
        VAR="$v" \
        BASELINE_FILE="$BASELINE_FILE" \
        FUTURE_FILE="$future_file" \
        OUT_DIR="$OUT_DIR" \
        TMP_DIR="$TMP_DIR" \
        FUTURE_TAG="$future_tag" \
        BASELINE_TAG="$BASELINE_TAG" \
        OUT_PREFIX="${DELTA_PREFIX}" \
        DELTA_MODE="$delta_mode" \
        LOG_RATIO_FLOOR="$log_ratio_floor" \
        LOG_RATIO_INVALID_POLICY="$log_ratio_invalid_policy" \
        LOG_RATIO_MIN_FACTOR="$log_ratio_min_factor" \
        LOG_RATIO_MAX_FACTOR="$log_ratio_max_factor" \
        REGRID_DELTA="$regrid_delta" \
        GRIDFILE="$gridfile" \
        METHOD="$method" \
        REGRID_OUT_DIR="$regrid_out_dir" \
        REGRID_SUFFIX="$regrid_suffix" \
        CLIMATOLOGY_MODE="$CLIMATOLOGY_MODE" \
        DELTA_SCRATCH_ROOT="$DELTA_SCRATCH_ROOT" \
        sbatch --parsable \
        ${sbatch_extra_args[@]+"${sbatch_extra_args[@]}"} \
        --job-name="delta_${future_tag}_${v}" \
        "$CORE_SCRIPT")
      echo "  submitted MODEL=${model} SCENARIO=${scen} MEMBER=${member} VAR=${v} WINDOW=${future_tag} TARGET=${target_family} DELTA_MODE=${delta_mode} LOG_RATIO_FLOOR=${log_ratio_floor} LOG_RATIO_POLICY=${log_ratio_invalid_policy} LOG_RATIO_FACTOR_BOUNDS=${log_ratio_min_factor}:${log_ratio_max_factor} REGRID_DELTA=${regrid_delta} as jobid=${jid}"
    else
      echo "WARN: Missing ${future_tag} climatology for VAR=${v}: ${future_file}"
    fi
  done
done

echo "Done."
