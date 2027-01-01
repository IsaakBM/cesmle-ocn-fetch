# ==============================================================================
#  Check one isolated viewer input tree against the Phase 5 paper inventory
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  Sourced by the staging and COG runners. Define functions only.
#  Read local files and print the eligible raster paths. No writes or submission.
# ==============================================================================

check_delivery_mode() {
  case "${DRY_RUN}" in
    yes)
      if [[ "${EXPECT_LAYERS_ROWS-0}" != 0 ]]; then
        echo "ERROR: Layer row counts must be zero" >&2
        return 1
      fi
      if [[ "${PRODUCT_FAMILIES-depths}" != depths || "${RESOLUTION-0p05}" != 0p05 ||
            "${STAGE_DEPTHS-yes}" != yes ]]; then
        echo "ERROR: Preview requires depths only, surface included, at 0p05." >&2
        return 1
      fi
      ;;
    no)
      if [[ -n "${DELIVERY_ROOT+x}${DELIVERY_LIST+x}${DELIVERY_SHA256+x}" ]]; then
        echo "ERROR: Phase 5 is offline only." >&2
        return 1
      fi
      ;;
    *) echo "ERROR: DRY_RUN must be yes or no" >&2; return 1 ;;
  esac
}


preview_delivery() {
  local stage="$1" root="$2" count
  local -a options=()
  for count in "${EXPECT_DEPTHS_ROWS-}" "${EXPECT_COMBINED_ROWS-}"; do
    if [[ -n "${count}" ]]; then
      [[ "${count}" =~ ^[0-9]+$ ]] || { echo "ERROR: Invalid row counts" >&2; return 1; }
      options+=(--expect-rows "${count}")
    fi
  done

  echo "Preview only. No jobs will be submitted."
  python3 -IB "${SCRIPT_DIR}/../../ocean_pipeline.py" delivery \
    --node-table "${PAPER_NODE_TABLE:?Select the saved Step 16 CSV}" \
    --source-root "${DELIVERY_ROOT:?Select a dedicated original tree}" \
    --source-list "${DELIVERY_LIST:?Select the reviewed offline list}" \
    --source-sha256 "${DELIVERY_SHA256:?Supply its independent SHA-256}" \
    "--${stage}" "${root}" ${options[@]+"${options[@]}"}
}
