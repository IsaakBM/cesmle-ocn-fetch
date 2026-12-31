#!/usr/bin/env bash
# ==============================================================================
#  Runner for curated ocean downscaling pelagic-layer aggregation
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Historical vertical products on main. Keep the matching bin definition.
#  bash scripts/runners/products/run_aggregate_ocean_downscaling_products_pelagic_layers.sh
#  Reads SOURCE_ROOT. Running or sourcing creates logs and submits jobs.
# ==============================================================================

# ==============================================================================
#  1. Select the product tree and model exclusions
# ==============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL_SCRIPT="${SCRIPT_DIR}/../../tools/aggregate_ocean_downscaling_products_by_depth_bins.sh"
LOG_DIR="/home/sandbox-sparc/cesmle-ocn-fetch/logs"
SOURCE_ROOT="${SOURCE_ROOT:-/home/SB5/ocean_downscaling_products}"
TARGET_ROOT="${TARGET_ROOT:-/home/SB5/ocean_downscaling_products_pelagic}"
OVERWRITE="${OVERWRITE:-no}"
VARS="${VARS:-auto}"
INCLUDE_BASELINE="${INCLUDE_BASELINE:-yes}"
INCLUDE_FUTURE="${INCLUDE_FUTURE:-yes}"
FUTURE_MODELS="${FUTURE_MODELS:-auto}"
# Production selection: omit retired branches; retain discovery of new models.
EXCLUDE_FUTURE_MODELS="${EXCLUDE_FUTURE_MODELS-cesm_f09_g16 legacy_downscaled_rcp85}"
EXCLUDE_NODES="${EXCLUDE_NODES:-${SBATCH_EXCLUDE:-}}"
read -r -a VAR_LIST <<< "${VARS}"
read -r -a FUTURE_MODEL_LIST <<< "${FUTURE_MODELS}"
read -r -a EXCLUDE_FUTURE_MODEL_LIST <<< "${EXCLUDE_FUTURE_MODELS}"

for flag_name in INCLUDE_BASELINE INCLUDE_FUTURE; do
  flag_value="${!flag_name}"
  if [[ "${flag_value}" != "yes" && "${flag_value}" != "no" ]]; then
    echo "ERROR: ${flag_name} must be yes or no"
    exit 1
  fi
done


# ==============================================================================
#  2. Check the worker and select historical subtrees
# ==============================================================================

source "${SCRIPT_DIR}/../../lib/delivery/vertical_subtrees.sh"

mkdir -p "${LOG_DIR}"

if [[ ! -x "${TOOL_SCRIPT}" ]]; then
  echo "ERROR: Tool script not found or not executable: ${TOOL_SCRIPT}"
  exit 1
fi

if [[ ! -d "${SOURCE_ROOT}" ]]; then
  echo "ERROR: SOURCE_ROOT does not exist: ${SOURCE_ROOT}"
  exit 1
fi

select_aggregate_subtrees


# ==============================================================================
#  3. Retain the original resource and output settings
# ==============================================================================

echo "Submitting curated ocean product pelagic-layer aggregation jobs by subtree:"
echo "SOURCE ROOT: ${SOURCE_ROOT}"
echo "TARGET ROOT: ${TARGET_ROOT}"
echo "OVERWRITE  : ${OVERWRITE}"
echo "VARS          : ${VARS}"
echo "INCLUDE BASE  : ${INCLUDE_BASELINE}"
echo "INCLUDE FUTURE: ${INCLUDE_FUTURE}"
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
      --job-name="pel_${job_tag}" \
      "${sbatch_args[@]}" \
      --output="${LOG_DIR}/pelagic_layers_${job_tag}_%j.out" \
      --error="${LOG_DIR}/pelagic_layers_${job_tag}_%j.err" \
      --export=ALL,BIN_SET=pelagic,IN_ROOT="${subtree}",OUT_ROOT="${out_subtree}",OVERWRITE="${OVERWRITE}",VARS="${VARS}",FUTURE_MODELS="${FUTURE_MODELS}",EXCLUDE_FUTURE_MODELS="${EXCLUDE_FUTURE_MODELS}" \
      "${TOOL_SCRIPT}"
  )
  echo "  submitted SUBTREE=${rel_path} as jobid=${jid}"
done

echo "Done."
