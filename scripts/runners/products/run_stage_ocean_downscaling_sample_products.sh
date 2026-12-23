#!/usr/bin/env bash
# ==============================================================================
#  Runner for Shiny-viewer sample product staging
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
# ==============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL_SCRIPT="${SCRIPT_DIR}/../../tools/stage_ocean_downscaling_sample_products.sh"
LOG_DIR="/home/sandbox-sparc/cesmle-ocn-fetch/logs"

PARTITION="${PARTITION:-grit_nodes}"
NODES="${NODES:-1}"
NTASKS="${NTASKS:-1}"
CPUS_PER_TASK="${CPUS_PER_TASK:-1}"
MEMORY="${MEMORY:-16G}"
WALLTIME="${WALLTIME:-04:00:00}"


DEPTHS_SOURCE_ROOT="${DEPTHS_SOURCE_ROOT:-/home/SB5/ocean_downscaling_products_depths_geotiff}"
STAGE_ROOT="${STAGE_ROOT:-/home/SB5/ocean_downscaling_sample_products_geotiff}"
RESOLUTION="${RESOLUTION:-0p05}"

MEMBER="${MEMBER:-001}"
PHYSICAL_VARS="${PHYSICAL_VARS:-thetao so uo}"
# Raster products only. Provenance JSON sidecars stay with reproducibility
# archives and are not staged for viewer/sample delivery.
EXTENSIONS="${EXTENSIONS:-tif tiff}"
DRY_RUN="${DRY_RUN:-yes}"
OVERWRITE="${OVERWRITE:-yes}"
STAGE_MANIFESTS="${STAGE_MANIFESTS:-yes}"

EXCLUDE_FUTURE_MODELS="${EXCLUDE_FUTURE_MODELS:-cesm_f09_g16 legacy_downscaled_rcp85}"
EXCLUDE_FUTURE_SCENARIOS="${EXCLUDE_FUTURE_SCENARIOS:-rcp85}"

if [[ "${PRODUCT_FAMILIES:-depths}" != depths || "${STAGE_DEPTHS:-yes}" != yes ||
      -n "${LAYERS_SOURCE_ROOT:-}" || -n "${PELAGIC_SOURCE_ROOT:-}" ||
      "${CLEAN_STAGE_ROOT:-no}" != no ]]; then
  echo "ERROR: Only individual depths are supported. Stage into a fresh directory without cleanup." >&2
  exit 1
fi
if [[ ! -d "$DEPTHS_SOURCE_ROOT" || "$DEPTHS_SOURCE_ROOT" =~ /ocean_downscaling_products_(layers|pelagic) ]]; then
  echo "ERROR: Expected individual-depth GeoTIFFs at $DEPTHS_SOURCE_ROOT" >&2
  exit 1
fi
# Keep archived trees intact, including when an old environment requests cleanup.
for root in "$STAGE_ROOT"; do
  for retired in layers pelagic; do
    for path in "$root/$retired" "$root/manifests/${retired}_geotiff_manifest.csv"; do
      if [[ -e "$path" || -L "$path" ]]; then
        echo "ERROR: Mixed catalogue at $root. Choose a fresh depths-only tree." >&2
        exit 1
      fi
    done
  done
done

mkdir -p "${LOG_DIR}"

if [[ ! -x "${TOOL_SCRIPT}" ]]; then
  echo "ERROR: Tool script not found or not executable: ${TOOL_SCRIPT}"
  exit 1
fi

echo "Submitting Shiny-viewer sample product staging job:"
echo "DEPTHS SOURCE  : ${DEPTHS_SOURCE_ROOT}"
echo "STAGE ROOT     : ${STAGE_ROOT}"
echo "RESOLUTION     : ${RESOLUTION}"
echo "FUTURE LAYOUT  : future/<model>/<realization_or_statistic>/<scenario>/<variable>/<window>/<resolution>"
echo "REALIZATION    : first sorted per non-ensemble model/scenario/variable/window"
echo "EXCLUDE MODELS : ${EXCLUDE_FUTURE_MODELS}"
echo "EXCLUDE SCEN.  : ${EXCLUDE_FUTURE_SCENARIOS}"
echo "DRY RUN        : ${DRY_RUN}"
echo "STAGE MANIFESTS: ${STAGE_MANIFESTS}"

jid=$(
  sbatch --parsable \
    --job-name="stage_sample_products" \
    --partition="${PARTITION}" \
    --nodes="${NODES}" \
    --ntasks="${NTASKS}" \
    --cpus-per-task="${CPUS_PER_TASK}" \
    --mem="${MEMORY}" \
    --time="${WALLTIME}" \
    --output="${LOG_DIR}/stage_sample_products_%j.out" \
    --error="${LOG_DIR}/stage_sample_products_%j.err" \
    --export=ALL,DEPTHS_SOURCE_ROOT="${DEPTHS_SOURCE_ROOT}",STAGE_ROOT="${STAGE_ROOT}",RESOLUTION="${RESOLUTION}",MEMBER="${MEMBER}",PHYSICAL_VARS="${PHYSICAL_VARS}",EXTENSIONS="${EXTENSIONS}",DRY_RUN="${DRY_RUN}",OVERWRITE="${OVERWRITE}",STAGE_MANIFESTS="${STAGE_MANIFESTS}",EXCLUDE_FUTURE_MODELS="${EXCLUDE_FUTURE_MODELS}",EXCLUDE_FUTURE_SCENARIOS="${EXCLUDE_FUTURE_SCENARIOS}" \
    "${TOOL_SCRIPT}"
)

echo "Submitted sample product staging as jobid=${jid}"
