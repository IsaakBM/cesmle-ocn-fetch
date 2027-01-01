# ==============================================================================
#  Adapt the pilot's frozen donor lookup and shallow fill to whole-period salinity
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Scientific review remains necessary.
#
#  Imported by scripts/tools/benchmark_salinity.py. Read the pinned worker
#  and return two programs in memory. No writes, submissions or activation.
#  Isaac Brito-Morales's baseline and the pilot remain separate and unchanged.
# ==============================================================================

"""Keep the complete original calculation except for two measured substitutions."""

from hashlib import sha256
import inspect
from pathlib import Path

import numpy as np


WORKER = Path(__file__).resolve().parents[1] / "core/add_anomaly_to_baseline_with_coastal_fill.slurm.sh"
REVISION = "beea468c7bda02b78059641ee6680923b43394ff"
ORIGINAL = "ece5e2c9a7ee9ce68579eaea5ce66d22c88d433e5b39accf9c2d5a80d63c8ef0"
PILOT = "6fe074fe0e421b5c2d90e1610f48c5e0710f7a9b"


# ==============================================================================
#  1. Copy the first finite output upwards in each water column
# ==============================================================================

def fill_top_columns(flat):
    """Use the salinity output itself as the donor boundary in every column."""
    unseen = np.ones(flat.shape[1], dtype=bool)
    count, first = 0, None
    for level, row in enumerate(flat):
        new = unseen & np.isfinite(row)
        if not new.any():
            continue
        if first is None:
            first = level
        unseen[new] = False
        if level:
            # By construction every shallower value here is non-finite.
            columns = np.flatnonzero(new)
            for above in range(level):
                flat[above, columns] = row[columns]
            count += level * columns.size
    return count, first


# ==============================================================================
#  2. Apply only the reviewed salinity changes to the exact baseline bytes
# ==============================================================================

def replace_once(text, before, after):
    if text.count(before) != 1:
        raise ValueError("Unexpected worker layout")
    return text.replace(before, after)


def programs():
    """Retain the original shell, xarray I/O, arithmetic and QC as one source."""
    raw = WORKER.read_bytes()
    if sha256(raw).hexdigest() != ORIGINAL:
        raise ValueError("Unexpected comparison baseline")
    original = raw.decode()
    start = original.index("def fill_slice_distance_weighted(")
    stop = original.index("def fill_slice_require_complete(", start)
    bounded = original[start:stop]
    fast = replace_once(
        bounded,
        "    filled = np.array(data2d, dtype=float, copy=True)\n"
        "    source = np.array(data2d, dtype=float, copy=True)",
        "    source = np.asarray(data2d, dtype=float)\n"
        "    filled = source.copy()",
    )

    # The bounded search must see only original donors. Leave the later
    # queue, where a repaired neighbour can become a donor, entirely intact.
    fast = replace_once(
        fast, "padded_wet = np.pad(wet, max_radius, mode=\"constant\", constant_values=False)",
        "padded_valid = np.pad(wet & np.isfinite(source), max_radius, constant_values=False)",
    )
    fast = replace_once(
        fast, "padded_wet[neigh_y, neigh_x] & np.isfinite(padded_vals[neigh_y, neigh_x])",
        "padded_valid[neigh_y, neigh_x]",
    )
    candidate = replace_once(original, bounded, inspect.getsource(fill_top_columns) + "\n" + fast)
    start = candidate.index("        first_valid_indices =", candidate.index("if fill_top_missing:\n"))
    stop = candidate.index("        filled_arr = flat.reshape", start)
    candidate = replace_once(candidate, candidate[start:stop],
                             "        filled_top_count, first_valid_index = fill_top_columns(flat)\n\n")
    start = candidate.index("        valid_indices = first_valid_indices[")
    stop = candidate.index("# Reapply the categorical", start)
    candidate = replace_once(candidate, candidate[start:stop], "")
    guard = '''if (base_var != "so" or anom_var != "so" or anomaly_mode != "additive"
        or "${CLIMATOLOGY_MODE}" != "whole" or coastal_fill_method != "distance_weighted"):
    raise ValueError("Expected whole additive salinity")
'''
    line = "da_base = ds_base[base_var]"
    candidate = replace_once(candidate, line, guard + line)
    for counter, stage in (("coastal_fill_count += added", "bounded"),
                           ("coastal_force_fill_count += forced_added", "propagation")):
        indent = " " * (8 if stage == "bounded" else 12)
        progress = f'print("[DEPTH] {stage}", idx + 1, "of", len(flat_anom), flush=True)'
        candidate = replace_once(candidate, indent + counter, indent + counter + "\n" + indent + progress)
    return {"original": raw, "optimized": candidate.encode()}
