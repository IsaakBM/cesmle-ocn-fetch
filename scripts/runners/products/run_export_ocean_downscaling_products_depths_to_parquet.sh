#!/usr/bin/env bash
# ==============================================================================
#  Runner for curated ocean downscaling individual-depth NetCDF to Parquet export
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Check settings before submission.
#
#  Convert selected individual-depth NetCDF subtrees to Parquet.
#  SOURCE_ROOT="${depth_tree:?}" TARGET_ROOT="${parquet_tree:?}" \
#    bash scripts/runners/products/run_export_ocean_downscaling_products_depths_to_parquet.sh
#  Requires Bash 4 or later. Running or sourcing submits jobs and writes logs.
# ==============================================================================


# ==============================================================================
#  1. Resolve paired NetCDF and Parquet trees
# ==============================================================================

# MAX_DEPTH_M selects default directories here. Each explicit root overrides
# its own default. The source tree already determines which depths are present.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL_SCRIPT="${SCRIPT_DIR}/../../tools/export_ocean_downscaling_products_to_parquet.sh"
LOG_DIR="/home/sandbox-sparc/cesmle-ocn-fetch/logs"

MAX_DEPTH_M="${MAX_DEPTH_M:-}"
MAX_DEPTH_M_LOWER="${MAX_DEPTH_M,,}"
if [[ -z "${SOURCE_ROOT:-}" ]]; then
  if [[ -n "${MAX_DEPTH_M}" && "${MAX_DEPTH_M_LOWER}" != "all" ]]; then
    SOURCE_ROOT="/home/SB5/ocean_downscaling_products_depths"
  else
    SOURCE_ROOT="/home/SB5/ocean_downscaling_products_bydepth"
  fi
fi

if [[ -z "${TARGET_ROOT:-}" ]]; then
  if [[ -n "${MAX_DEPTH_M}" && "${MAX_DEPTH_M_LOWER}" != "all" ]]; then
    TARGET_ROOT="/home/SB5/ocean_downscaling_products_depths_parquet"
  else
    TARGET_ROOT="/home/SB5/ocean_downscaling_products_bydepth_parquet"
  fi
fi

# ==============================================================================
#  2. Set the replacement policy and whole-model filters
# ==============================================================================

OVERWRITE="${OVERWRITE:-no}"
FUTURE_MODELS="${FUTURE_MODELS:-auto}"
# Production selection: omit retired branches; retain discovery of new models.
EXCLUDE_FUTURE_MODELS="${EXCLUDE_FUTURE_MODELS-cesm_f09_g16 legacy_downscaled_rcp85}"
EXCLUDE_NODES="${EXCLUDE_NODES:-${SBATCH_EXCLUDE:-}}"
read -r -a FUTURE_MODEL_LIST <<< "${FUTURE_MODELS}"
read -r -a EXCLUDE_FUTURE_MODEL_LIST <<< "${EXCLUDE_FUTURE_MODELS}"


# ==============================================================================
#  3. Keep baseline fields and check future models against both lists
# ==============================================================================

# Test exclusions first, even for a model named in FUTURE_MODELS.

contains_word() {
  local needle="$1"
  shift
  local candidate

  for candidate in "$@"; do
    [[ "${candidate}" == "${needle}" ]] && return 0
  done
  return 1
}

include_subtree() {
  local subtree="$1"
  local rel_path model

  rel_path="${subtree#${SOURCE_ROOT}/}"
  case "${rel_path}" in
    baseline/*)
      return 0
      ;;
    future/*)
      model="${rel_path#future/}"
      model="${model%%/*}"
      if [[ -n "${EXCLUDE_FUTURE_MODELS}" ]] \
        && contains_word "${model}" "${EXCLUDE_FUTURE_MODEL_LIST[@]}"; then
        return 1
      fi

      if [[ "${FUTURE_MODELS}" != "auto" ]] \
        && ! contains_word "${model}" "${FUTURE_MODEL_LIST[@]}"; then
        return 1
      fi
      return 0
      ;;
    *)
      return 0
      ;;
  esac
}


# ==============================================================================
#  4. Validate inputs and enumerate sorted subtrees
# ==============================================================================

mkdir -p "${LOG_DIR}"

if [[ ! -x "${TOOL_SCRIPT}" ]]; then
  echo "ERROR: Tool script not found or not executable: ${TOOL_SCRIPT}"
  exit 1
fi

if [[ ! -d "${SOURCE_ROOT}" ]]; then
  echo "ERROR: SOURCE_ROOT does not exist: ${SOURCE_ROOT}"
  exit 1
fi

mapfile -t SUBTREES < <(
  while IFS= read -r subtree; do
    include_subtree "${subtree}" && printf '%s\n' "${subtree}"
  done < <(
    find "${SOURCE_ROOT}/baseline" "${SOURCE_ROOT}/future" \
      -mindepth 1 \
      -maxdepth 1 \
      -type d \
      ! -name 'tmp*' \
      2>/dev/null | sort
  )
)
if (( ${#SUBTREES[@]} == 0 )); then
  echo "ERROR: No baseline/future variable directories found under: ${SOURCE_ROOT}"
  exit 1
fi


# ==============================================================================
#  5. Report the selection and submit one job per subtree
# ==============================================================================

echo "Submitting curated ocean product individual-depth Parquet export jobs by subtree:"
echo "SOURCE ROOT: ${SOURCE_ROOT}"
echo "TARGET ROOT: ${TARGET_ROOT}"
echo "MAX DEPTH M: ${MAX_DEPTH_M:-<all>}"
echo "OVERWRITE  : ${OVERWRITE}"
echo "FUTURE MODELS : ${FUTURE_MODELS}"
echo "EXCLUDE FUTURE: ${EXCLUDE_FUTURE_MODELS:-<none>}"
echo "EXCLUDE NODES : ${EXCLUDE_NODES:-<none>}"

for subtree in "${SUBTREES[@]}"; do
  rel_path="${subtree#${SOURCE_ROOT}/}"
  out_subtree="${TARGET_ROOT}/${rel_path}"
  job_tag="$(echo "${rel_path}" | tr '/' '_' | tr -cd '[:alnum:]_')"

  sbatch_args=()
  if [[ -n "${EXCLUDE_NODES}" ]]; then
    sbatch_args+=(--exclude="${EXCLUDE_NODES}")
  fi

  jid=$(
    sbatch --parsable \
      --job-name="pqD_${job_tag}" \
      "${sbatch_args[@]}" \
      --output="${LOG_DIR}/parquet_depths_${job_tag}_%j.out" \
      --error="${LOG_DIR}/parquet_depths_${job_tag}_%j.err" \
      --export=ALL,IN_ROOT="${subtree}",OUT_ROOT="${out_subtree}",OVERWRITE="${OVERWRITE}",FUTURE_MODELS="${FUTURE_MODELS}",EXCLUDE_FUTURE_MODELS="${EXCLUDE_FUTURE_MODELS}" \
      "${TOOL_SCRIPT}"
  )
  echo "  submitted SUBTREE=${rel_path} as jobid=${jid}"
done

echo "Done."
