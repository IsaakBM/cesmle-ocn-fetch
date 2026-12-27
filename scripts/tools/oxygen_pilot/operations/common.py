#!/usr/bin/env python3
# ==============================================================================
#  Shared inputs and receipt checks for the oxygen release
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Read the existing worker configuration and verified receipts
#    - Resolve only the requested future product and model paths
#
#  Imported by the operator tools in this directory.
# ==============================================================================

"""Keep the validated rebuild bundle separate from the operator tools."""

# ruff: noqa: E402
import sys
from pathlib import Path
import json
import os

# ==============================================================================
# Shared worker imports
# ==============================================================================

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import rebuild as r  # noqa: F401
import rebuild_products as b
import phase5 as p
import phase5_checkpoint as cp
from phase5_checkpoint import require

# ==============================================================================
# Configuration
# ==============================================================================

STATE = Path.home() / ".oxygen-rebuild"
UK = "UKESM1-0-LL"
VARIABLES = "thetao so ph o2 chl uo vo zos mlotst siconc current_speed".split()
REFERENCE_PIN = r.recovery.REFERENCE_PIN

PIN = "694c170534a94a373fa333aa3b9d44ff5c0808c6e678b83625ff707a8e23b4f6"
KIT_NAME = "oxygen-rebuild-" + PIN[:12] + "-recovery-v3"


def indices(text):
    """Parse explicit, bounded array ranges without shell evaluation."""
    result = set()
    for item in text.split(","):
        parts = item.split("-")
        require(
            len(parts) in (1, 2) and all(v.isdecimal() for v in parts), "Expected indices or ranges"
        )
        lo, hi = int(parts[0]), int(parts[-1])
        require(0 <= lo <= hi < len(b.GROUPS), "Index outside plan")
        result.update(range(lo, hi + 1))
    return sorted(result)


def folder(i):
    return STATE / f"group-{i:03d}"


def member(model):
    return p.inputs((model, *b.GROUPS[0]))["future"].parents[3].name


def variable_path(path, var):
    """Substitute only the variable directory and file token."""
    return Path(*[var if k == "o2" else k.replace("_o2_", f"_{var}_") for k in path.parts])


def write_json(path, data):
    with path.open("x") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)


def private_out(path):
    require(not path.exists() and not path.is_symlink(), "Select a new report directory")
    require(not path.resolve().is_relative_to(p.SB5), "Keep diagnostics outside SB5")
    path.mkdir(mode=0o700, parents=True)
    return path


# ==============================================================================
# Verify saved work without making changes
# ==============================================================================


def receipt(i, published=True):
    state = folder(i)
    require(not os.path.lexists(state / "publishing.json"), "Unfinished switch or cleanup")
    if published:
        saved = cp.load(state / "published.json")
        paths = b.targets(p.SB5, b.GROUPS[i])
        require(
            saved["targets"] == {k: str(v) for k, v in paths.items()}, "Unexpected release paths"
        )
        report = saved["report"]
        require(
            {k: v[1] for k, v in saved["published"].items()} == report["outputs"], "Output mismatch"
        )
    else:
        report = cp.load(state / "validated.json")
        if i == 8 and report["code"] == REFERENCE_PIN:
            group = b.GROUPS[i]
            context = cp.digest([PIN, i, group, b.SHAPES, str(p.SB5)])
            original = r.recovery.original_group(state, i, group, context, b.SHAPES, p.SB5)
            require(original and original[1] == report, "Unverified original group 8")
    require(
        tuple(report["group"]) == b.GROUPS[i]
        and (report["code"] == PIN or (i == 8 and report["code"] == REFERENCE_PIN))
        and len(report["outputs"]) == 38,
        "Wrong group or bundle",
    )
    return report


def check_coverage(report, reference=None):
    """Validate each support histogram and optionally match the global trial."""
    import csv

    for grid in b.GRIDS:
        rows = report["coverage"][grid]
        require(len(rows) == 50, "Incomplete depth coverage")
        if reference:
            with (reference / f"coverage-{grid}.csv").open() as f:
                trial = list(csv.DictReader(f))
            require(len(trial) == len(rows), "Wrong trial depth count")
        for k, row in enumerate(rows):
            counts = row["counts"]
            require(
                len(counts) == 6 and min(counts) >= 0 and sum(counts) == row["wet"],
                "Invalid histogram",
            )
            if reference:
                t = trial[k]
                require(
                    abs(float(t["depth_m"]) - row["depth"]) < 1e-5
                    and int(t["wet"]) == row["wet"]
                    and counts == [int(t[f"n{n}"]) for n in range(6)],
                    f"Global trial differs at {grid} level {k}",
                )
