# ==============================================================================
#  Resolve catalogue files and order member, ensemble and delivery work
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. No scientific calculations or job submission.
#
#  Imported by scripts/ocean_pipeline.py for graph and workflow.
#  Read verified inventory and catalogue records. Return a synthetic task graph.
#  See docs/ocean_pipeline.md for an offline example.
# ==============================================================================

"""Choose files by required months. Keep scientific and delivery gates explicit."""

from collections import defaultdict
import csv
import io
from pathlib import Path
import re

from paper_selection import PERIODS, operations, plan, require


# ==============================================================================
#  1. Resolve exactly the contributing months, including previous-year December
# ==============================================================================

SEASONS = {"DJF": (0, 1, 2), "MAM": (3, 4, 5), "JJA": (6, 7, 8), "SON": (9, 10, 11)}


def months(window, period, calendar):
    first, last = map(int, window.split("-"))
    if period == "whole":
        return sorted(calendar.expected_months(f"{first}-01", f"{last}-12"))
    offsets = (int(period),) if period.isdigit() else SEASONS[period]
    return [calendar.month_index(f"{year}-01") + offset - 1
            for year in range(first, last + 1) for offset in offsets]


def select_files(rows, product, model, member, experiment, needed, calendar):
    """Reject gaps, overlapping files, duplicate identities and mixed versions."""
    variable = product["variable"]
    prefix = "_".join((variable, product["source_table"], model, experiment, member, "gn"))
    selected = {}
    versions = set()
    covered = set()
    for row in rows:
        filename = row["filename"]
        match = re.fullmatch(re.escape(prefix) + r"_(\d{4})(\d{2})-(\d{4})(\d{2})\.nc", filename)
        require(match and row["member_id"] == member and row["grid_label"] == "gn"
                and row["table_id"] == product["source_table"], "Wrong file or member")
        first = calendar.month_index(f"{match[1]}-{match[2]}")
        last = calendar.month_index(f"{match[3]}-{match[4]}")
        require(first <= last, "Reversed catalogue dates")
        overlap = {month for month in needed if first <= month <= last}
        if not overlap:
            continue
        require(not covered.intersection(overlap), "Duplicate source month")
        covered.update(overlap)
        _, version, name = row["url"].rsplit("/", 2)
        require(name == filename and re.fullmatch(r"v\d+", version)
                and row["checksum_type"] == "SHA256" and re.fullmatch("[a-fA-F0-9]{64}", row["checksum"]),
                "Missing version or source checksum")
        versions.add(version)
        selected[filename] = row["checksum"].lower()
    require(covered == needed and len(versions) == 1, f"Incomplete or mixed sources for {prefix}")
    return dict(version=versions.pop(), files=selected)


def sources(requests, raw, calendar):
    product = requests[0]["product"]
    if product["source_manifest"] == "via_components":
        return {}, {}
    reference = product["reference_window"]
    future = requests[0]["window"]
    scenario = requests[0]["scenario"]
    periods = requests[0]["groups"].values()
    windows = {"historical": reference, scenario: future}
    demand = {key: {p: months(window, p, calendar) for p in periods}
              for key, window in windows.items()}
    series = defaultdict(list)
    for row in csv.DictReader(io.StringIO(raw.decode()), strict=True):
        if row["variable_id"] == product["variable"] and row["experiment_id"] in windows:
            series[row["source_id"], row["experiment_id"]].append(row)

    catalogue = {}
    for request in requests:
        model = request["model"]
        catalogue[model] = {}
        for experiment, groups in demand.items():
            needed = set().union(*groups.values())
            catalogue[model][experiment] = select_files(
                series[model, experiment], product, model, request["member"], experiment,
                needed, calendar,
            )
    labels = {key: {p: [calendar.month_label(month) for month in values]
                    for p, values in groups.items()} for key, groups in demand.items()}
    return catalogue, labels


def verify_downloads(catalogue, directory, observer):
    """Optional read-only comparison of a flat local copy with the catalogue."""
    require(directory.is_absolute() and directory.resolve(strict=True) == directory
            and directory.is_dir(), "Expected an absolute local source directory without links")
    checked = {}
    for experiments in catalogue.values():
        for record in experiments.values():
            for name, digest in record["files"].items():
                require(Path(name).name == name and name not in checked, "Ambiguous source path")
                checked[name] = observer.read(directory / name, digest, product=True)
    require(checked, "No independent catalogue files to check")
    return checked


# ==============================================================================
#  2. Share preparation across periods and require every intended contributor
# ==============================================================================

def build(local, selection, raw, calendar, scripts):
    variable = selection["variable"]
    require(variable in local.products, "Unknown paper field")
    row = local.products[variable]
    all_models = selection["model"] == "all"
    models = [item.split("/")[0] for item in row["model_members"].split("|")]
    if not all_models:
        models = [selection["model"]]
    requests = [plan(local, **{**selection, "model": model}) for model in models]
    first = requests[0]
    period_groups = first["groups"]
    catalogue, demand = sources(requests, raw, calendar)
    tasks = {}
    deferred = []
    diagnostic = row["scope"] == "diagnostic_only"
    # Only the first member field uses the original sparse slot. Additional
    # work has separate local indices and always retains the source group.
    extra = len(PERIODS) * len(row["scenarios"].split("|")) * len(row["ssp_windows"].split("|"))

    def add(stage, needs=(), *, group=None, model=None, original=False, delivery=False, **details):
        nonlocal extra
        index = group if original else str(extra)
        if not original:
            extra += 1
        require(index not in tasks and all(i in tasks for i in needs), "Invalid task order")
        tasks[index] = dict(stage=stage, needs=list(needs), model=model, group=group,
                            period=period_groups.get(group),
                            environment="ocean-delivery" if delivery else "ocean-core", **details)
        return index

    # Preserve blocked methods in the graph without inventing a fallback.
    if first["blocked"]:
        return dict(**selection, product=row, blocked=first["blocked"], tasks={}, stages=first["stages"],
                    required_inputs=row["input_fields"].split("|"), period_groups=period_groups,
                    catalogue=catalogue, months=demand, evidence=local.binding,
                    production_enabled=False, scope="blocked plan only")

    prepare, change, finish = operations(row, selection["resolution"])
    trusted = []
    if not diagnostic:
        trusted.append(add("trusted_baseline", dataset=row["baseline_dataset"],
                           window=row["reference_window"], vertical=row["vertical"]))
    prepared = {}
    for request in requests:
        model = request["model"]
        prepared[model] = add("prepare", model=model, member=request["member"],
                              operations=prepare,
                              table=row["source_table"], units=row["source_units"])

    validated = []
    viewers = []
    for group, period in period_groups.items():
        fields = []
        for request in requests:
            model = request["model"]
            delta = add("change", [prepared[model]], model=model, group=group, operations=change,
                        grid=row["delta_grid"], method=row["method"], unit_rule=row["unit_rule"])
            fields.append(add("member", [delta, *trusted], model=model, group=group,
                              original=model == models[0], member=request["member"],
                              operations=finish,
                              units=row["output_units"], method=row["method"], checks=row["checks"]))
        validated.extend(fields)
        if diagnostic:
            continue
        if all_models and period == "whole":
            stats = add("ensemble", fields, group=group, statistics=row["outputs"].split("|")[1:],
                        checks="cellwise counts, wet mask, mean with n >= 1, sample SD with n >= 2")
            validated.append(stats)
        elif all_models:
            deferred.append(f"{period} ensemble requires the reviewed subannual worker")
        if group in first["deferred"]["viewer_groups"]:
            viewers.append(group)

    # Keep full fields separate from bounded delivery slices. One shared
    # selection feeds both export paths. Counts never feed the viewer.
    if diagnostic:
        products = [add("delta_NetCDF", validated)]
    else:
        formats = row["pilot_delivery"].split("|")
        require(formats[:4] == ["NetCDF", "GeoTIFF", "Parquet", "COG_whole_0p05_no_counts"],
                "Review changed delivery rules")
        netcdf = add("NetCDF", validated, delivery=True, vertical=row["vertical"])
        slices = add("select_delivery", [netcdf], delivery=True, selection=formats[4])
        raster = add("GeoTIFF", [slices], delivery=True)
        table = add("Parquet", [slices], delivery=True)
        products = [netcdf, raster, table]
        if viewers:
            staged = add("stage_viewer", [raster], delivery=True, groups=viewers, include_counts=False)
            products.append(add("COG", [staged], delivery=True, groups=viewers, include_counts=False))
        deferred.append("Review the catalogue, depth limit and decoded derivatives before release")
    add("review_manifest", products, delivery=not diagnostic, publish=False)

    return dict(**selection, product=row, members={r["model"]: r["member"] for r in requests},
                production_enabled=False, scope="offline synthetic only", blocked=[], deferred=deferred,
                period_groups=period_groups, catalogue=catalogue, months=demand, tasks=tasks,
                groups={i: task["stage"] for i, task in tasks.items()},
                array=local.runner.array_spec(",".join(tasks) + "%1"), hold=True, requeue=False,
                nodes_per_element=1, tasks_per_element=1, evidence=local.binding, scripts=scripts)
