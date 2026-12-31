# ==============================================================================
#  Select subtrees for the historical layer and pelagic product runners
#
#  Original runner code by Isaac Brito-Morales (ibrito@conservation.org)
#  Shared helper prepared for Isaac Brito-Morales. SPDX-License-Identifier: MIT
#  No guarantees of correctness.
#
#  Source from scripts/runners/products only. Sourcing defines functions.
#  Read the caller's selection variables and return sorted paths in SUBTREES.
#  These functions do not submit jobs or write files.
# ==============================================================================


# ==============================================================================
#  1. Apply the model exclusions before accepting a future subtree
# ==============================================================================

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
  local subtree="$1" selection="$2"
  local rel_path model variable

  rel_path="${subtree#${SOURCE_ROOT}/}"
  case "${rel_path}" in
    baseline/*)
      if [[ "$selection" == export ]]; then
        [[ "$INCLUDE_BASELINE" == yes ]]
        return
      fi
      variable="${rel_path#baseline/}"
      variable="${variable%%/*}"
      if [[ "${VARS}" != "auto" ]] && ! contains_word "${variable}" "${VAR_LIST[@]}"; then
        return 1
      fi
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


# ==============================================================================
#  2. Identify inputs for bin aggregation
# ==============================================================================

select_aggregate_subtrees() {
  local subtree rel_path scenario_depth
  mapfile -t SUBTREES < <(
    while IFS= read -r subtree; do
      include_subtree "${subtree}" aggregate && printf '%s\n' "${subtree}"
    done < <({
      if [[ "${INCLUDE_BASELINE}" == "yes" ]]; then
        find "${SOURCE_ROOT}/baseline" -mindepth 1 -maxdepth 1 -type d ! -name 'tmp*' 2>/dev/null
      fi
      if [[ "${INCLUDE_FUTURE}" == "yes" ]]; then
        find "${SOURCE_ROOT}/future" -mindepth 1 -maxdepth 1 -type d ! -name 'tmp*' 2>/dev/null
      fi
    } | sort)
  )
  if (( ${#SUBTREES[@]} == 0 )); then
    echo "ERROR: No baseline/future aggregation subtrees found under: ${SOURCE_ROOT}"
    exit 1
  fi
}

# ==============================================================================
#  3. Identify inputs for raster and table export
# ==============================================================================

select_export_subtrees() {
  local subtree rel_path scenario_depth
  mapfile -t SUBTREES < <(
    while IFS= read -r subtree; do
      include_subtree "${subtree}" export && printf '%s\n' "${subtree}"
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

  if [[ "${SPLIT_ENSEMBLE_STATS}" == "yes" ]]; then
    expanded_subtrees=()
    for subtree in "${SUBTREES[@]}"; do
      rel_path="${subtree#${SOURCE_ROOT}/}"
      if [[ "${rel_path}" == "future/ensemble" ]]; then
        mapfile -t ensemble_stat_subtrees < <(
          find "${subtree}" \
            -mindepth 1 \
            -maxdepth 1 \
            -type d \
            ! -name 'tmp*' \
            2>/dev/null | sort
        )
        if (( ${#ensemble_stat_subtrees[@]} > 0 )); then
          expanded_subtrees+=("${ensemble_stat_subtrees[@]}")
        else
          expanded_subtrees+=("${subtree}")
        fi
      else
        expanded_subtrees+=("${subtree}")
      fi
    done
    SUBTREES=("${expanded_subtrees[@]}")
  fi

  if [[ "${SPLIT_FUTURE_SCENARIOS}" == "yes" ]]; then
    expanded_subtrees=()
    for subtree in "${SUBTREES[@]}"; do
      rel_path="${subtree#${SOURCE_ROOT}/}"
      if [[ "${rel_path}" == future/* ]]; then
        scenario_depth=2
        if [[ "${rel_path}" == future/ensemble/* ]]; then
          scenario_depth=1
        fi
        mapfile -t scenario_subtrees < <(
          find "${subtree}" \
            -mindepth "${scenario_depth}" \
            -maxdepth "${scenario_depth}" \
            -type d \
            ! -name 'tmp*' \
            2>/dev/null | sort
        )
        if (( ${#scenario_subtrees[@]} > 0 )); then
          expanded_subtrees+=("${scenario_subtrees[@]}")
        else
          expanded_subtrees+=("${subtree}")
        fi
      else
        expanded_subtrees+=("${subtree}")
      fi
    done
    SUBTREES=("${expanded_subtrees[@]}")
  fi
}
