# ==============================================================================
#  Resolve paper fields and their original sparse array indices
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Keep historical results separate.
#
#  Imported by scripts/ocean_pipeline.py. No execution on import.
#  Read verified inventory rows in memory and return a plan. No writes.
# ==============================================================================

"""Pure product selection. Keep environment checks in the planner."""

from copy import deepcopy


# ==============================================================================
#  1. Preserve period order across selections
# ==============================================================================

PERIODS = ("whole", "DJF", "MAM", "JJA", "SON", *(f"{i:02d}" for i in range(1, 13)))


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


# ==============================================================================
#  2. Resolve the member, grid, scientific route and delivery limits
# ==============================================================================

def operations(row, resolution):
    """Group shared preparation separately from period-specific work."""
    if row["method"] == "vector_magnitude":
        return [], [], ["pair aligned per-member uo and vo", "derive scalar speed", "field validation"]
    prepare = ["select source months", "prepare monthly grid"]
    if row["vertical"] != "surface":
        prepare.append("match GLORYS depths")
    change = ["matched climatologies", "change field"]
    finish = []
    if row["scope"] == "delivery":
        if row["baseline"].startswith("BGC"):
            finish.append("match hindcast change to GLORYS coast")
        finish.append(row["method"] + " transfer")
        if resolution == "0p25":
            finish.append("remap fine result to 0p25")
    return prepare, change, finish + ["field validation"]


def viewer_eligible(resolution, period, count=False):
    """Only whole-window fine-grid fields can enter the viewer."""
    return resolution == "0p05" and period == "whole" and not count


def method_holds(row, resolution, periods):
    """Apply the same scientific restrictions to planning and delivery."""
    require(resolution in row["output_grids"].split("|"), "Unsupported product grid")
    require(periods and len(set(periods)) == len(periods) and all(p in PERIODS for p in periods),
            "Use distinct whole, season or two-digit month labels")
    # Unresolved methods must never fall through to the generic additive worker.
    blocked = []
    if row["method_status"] not in ("main", "delta_only") or row["variable"] == "ph":
        blocked.append(row["known_gap"])
    modes = {"whole" if p == "whole" else "monthly" if p.isdigit() else "seasonal" for p in periods}
    if not modes.issubset(row["periods"].split("|")):
        blocked.append("Subannual derivation deferred")
    return blocked


def period_groups(row, scenario, window, periods):
    """Keep scientific IDs independent of contributor and delivery order."""
    scenarios = row["scenarios"].split("|")
    windows = row["ssp_windows"].split("|")
    require(scenario in scenarios and window in windows, "Unsupported selection")
    groups = {}
    for period in periods:
        index = (PERIODS.index(period) * len(scenarios) + scenarios.index(scenario)) * len(windows)
        groups[str(index + windows.index(window))] = period
    return groups


def plan(local, variable, model, scenario, window, resolution, periods):
    require(variable in local.products, "Unknown paper field")
    row = local.products[variable]
    members = dict(item.split("/") for item in row["model_members"].split("|"))
    require(model in members, "Unsupported selection")
    blocked = method_holds(row, resolution, periods)
    groups = period_groups(row, scenario, window, periods)
    array = local.runner.array_spec(",".join(groups) + "%1")

    prepare, change, finish = operations(row, resolution)
    result = dict(scope="offline synthetic only", production_enabled=False, product=deepcopy(row),
                  model=model, member=members[model], scenario=scenario, window=window,
                  resolution=resolution, groups=groups, array=array, hold=True, requeue=False,
                  nodes_per_element=1, tasks_per_element=1, environment="ocean-core",
                  stages=prepare + change + finish, blocked=blocked, evidence=deepcopy(local.binding))
    if row["scope"] == "delivery":
        # COGs for Shiny are a subset of the formats in the inventory.
        viewers = [i for i, p in groups.items() if viewer_eligible(resolution, p)]
        result["deferred"] = dict(ensemble="requires verified members and period support",
                                  environment="ocean-delivery", formats=row["pilot_delivery"],
                                  viewer_groups=viewers, viewer_counts=False,
                                  status="requires approved catalogue and scientific validation")
    return result
