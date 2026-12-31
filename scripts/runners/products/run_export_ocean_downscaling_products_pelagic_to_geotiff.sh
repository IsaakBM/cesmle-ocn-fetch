#!/usr/bin/env bash
# ==============================================================================
#  Runner for curated ocean downscaling pelagic NetCDF to GeoTIFF export
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Historical vertical products on main. Keep the matching bin definition.
#  bash scripts/runners/products/run_export_ocean_downscaling_products_pelagic_to_geotiff.sh
#  Reads SOURCE_ROOT. Running or sourcing creates logs and submits jobs.
# ==============================================================================

# ==============================================================================
#  1. Select the product tree and model exclusions
# ==============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL_SCRIPT="${SCRIPT_DIR}/../../tools/export_ocean_downscaling_products_to_geotiff.sh"
LOG_DIR="/home/sandbox-sparc/cesmle-ocn-fetch/logs"
SOURCE_ROOT="${SOURCE_ROOT:-/home/SB5/ocean_downscaling_products_pelagic}"
TARGET_ROOT="${TARGET_ROOT:-/home/SB5/ocean_downscaling_products_pelagic_geotiff}"
OVERWRITE="${OVERWRITE:-no}"
RESOLUTIONS="${RESOLUTIONS:-auto}"
FUTURE_MODELS="${FUTURE_MODELS:-auto}"
# Production selection: omit retired branches; retain discovery of new models.
EXCLUDE_FUTURE_MODELS="${EXCLUDE_FUTURE_MODELS-cesm_f09_g16 legacy_downscaled_rcp85}"
EXCLUDE_NODES="${EXCLUDE_NODES:-${SBATCH_EXCLUDE:-}}"
INCLUDE_BASELINE="${INCLUDE_BASELINE:-yes}"
SPLIT_ENSEMBLE_STATS="${SPLIT_ENSEMBLE_STATS:-yes}"
SPLIT_FUTURE_SCENARIOS="${SPLIT_FUTURE_SCENARIOS:-no}"
read -r -a FUTURE_MODEL_LIST <<< "${FUTURE_MODELS}"
read -r -a EXCLUDE_FUTURE_MODEL_LIST <<< "${EXCLUDE_FUTURE_MODELS}"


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

select_export_subtrees


# ==============================================================================
#  3. Retain the original resource and output settings
# ==============================================================================

echo "Submitting curated ocean product pelagic GeoTIFF export jobs by subtree:"
echo "SOURCE ROOT: ${SOURCE_ROOT}"
echo "TARGET ROOT: ${TARGET_ROOT}"
echo "OVERWRITE  : ${OVERWRITE}"
echo "RESOLUTIONS : ${RESOLUTIONS}"
echo "FUTURE MODELS : ${FUTURE_MODELS}"
echo "EXCLUDE FUTURE: ${EXCLUDE_FUTURE_MODELS:-<none>}"
echo "EXCLUDE NODES : ${EXCLUDE_NODES:-<none>}"
echo "INCLUDE BASELINE: ${INCLUDE_BASELINE}"
echo "SPLIT ENSEMBLE STATS: ${SPLIT_ENSEMBLE_STATS}"
echo "SPLIT FUTURE SCENARIOS: ${SPLIT_FUTURE_SCENARIOS}"
for subtree in "${SUBTREES[@]}"; do
  rel_path="${subtree#${SOURCE_ROOT}/}"
  out_subtree="${TARGET_ROOT}/${rel_path}"
  job_tag="$(echo "${rel_path}" | tr '/' '_' | tr -cd '[:alnum:]_')"
  tmp_subtree="${TARGET_ROOT}/tmp_export_geotiff/${job_tag}"
  sbatch_args=()
  if [[ -n "${EXCLUDE_NODES}" ]]; then
    sbatch_args+=(--exclude="${EXCLUDE_NODES}")
  fi
  jid=$(
    sbatch --parsable \
      --job-name="tifP_${job_tag}" \
      "${sbatch_args[@]}" \
      --output="${LOG_DIR}/geotiff_pelagic_${job_tag}_%j.out" \
      --error="${LOG_DIR}/geotiff_pelagic_${job_tag}_%j.err" \
      --cpus-per-task=5 \
      --export=ALL,IN_ROOT="${subtree}",OUT_ROOT="${out_subtree}",TMP_DIR="${tmp_subtree}",OVERWRITE="${OVERWRITE}",RESOLUTIONS="${RESOLUTIONS}",NPROC=5,FUTURE_MODELS="${FUTURE_MODELS}",EXCLUDE_FUTURE_MODELS="${EXCLUDE_FUTURE_MODELS}" \
      "${TOOL_SCRIPT}"
  )
  echo "  submitted SUBTREE=${rel_path} as jobid=${jid}"
done

echo "Done."
