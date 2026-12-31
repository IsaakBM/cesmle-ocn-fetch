#!/usr/bin/env python3
# ==============================================================================
#  Consume a single release and witness the immutable controller's claim
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Live handoff requires separate site review.
#
#  python3 -IB scripts/tools/oxygen_task_guard.py --help
#  Interface 3 supplies a verified program and module digest. Read its private
#  records, append admission decisions and preserve the original worker command.
#  Run tests with python3 -IB scripts/tools/test_oxygen_admission.py -v
# ==============================================================================

"""Consume an issued grant once, before entering the pinned remaining controller."""

import hashlib
import os
from pathlib import Path
import subprocess
import sys
from types import ModuleType


# ==============================================================================
#  1. Match the startup, the scheduler and the actual process to one release
# ==============================================================================

def check_execution(adm, journal, scheduler, env):
    state = journal.state
    adm.check_files(journal)
    entry = adm.verify_starts(journal, Path(env["TMPDIR"]))
    expected = dict(SLURM_JOB_ID=entry["job"], SLURM_JOB_NODELIST=entry["node"],
                    SLURM_ARRAY_JOB_ID=state["array"], SLURM_ARRAY_TASK_ID=state["current"],
                    SLURM_ARRAY_TASK_COUNT=str(len(state["groups"])),
                    SLURM_SUBMIT_DIR=state["kit"], SLURM_JOB_PARTITION=state["partition"],
                    SLURM_JOB_NAME=adm.JOB, SLURM_CLUSTER_NAME=state["cluster"],
                    OCEAN_RELEASE_ENV="ocean-core", OCEAN_RELEASE_LOCK=state["lock"],
                    O2_BUNDLE_SHA256=state["worker"], O2_PLAN_SHA256=state["plan_hash"])
    adm.require(all(env.get(k) == v for k, v in expected.items())
                and env.get("SLURM_RESTART_COUNT", "0") == "0", "Wrong guard execution")
    live, history = adm.observe(journal, scheduler)
    adm.require(live and live[0] == "RUNNING" and live[2] == entry["node"]
                and history == ("RUNNING", entry["job"], entry["node"]),
                "Cannot confirm the running allocation")
    current = adm.controller(state)
    adm.check_receipts(state, current)
    return entry, current


def claim(adm, work, scheduler, env, rows):
    """The frozen controller calls sacct after saving active, before r.run."""
    with adm.decision(work, wait=True) as journal:
        journal.expect("admitted")
        state = journal.state
        entry, current = check_execution(adm, journal, scheduler, env)
        index = state["current"]
        adm.require(entry == state["entry"] and current["active"] == {index: entry["job"]},
                    "Missing or mismatched durable controller claim")
        seen = set()
        for row in rows.splitlines():
            key, status, code = row.split("|")
            array, _, task = key.partition("_")
            expected = "COMPLETED" if task in state["done"] else "RUNNING" if task == index else "PENDING"
            adm.require(array == state["array"] and task in set(map(str, state["groups"]))
                        and task not in seen and status == expected and code == adm.EXIT_OK,
                        "Conflicting controller accounting")
            seen.add(task)
        adm.require({index, *state["done"]} <= seen, "Incomplete controller accounting")
        journal.save("claimed", claim_job=entry["job"], controller_accounting=rows)


# ==============================================================================
#  2. Keep the controller's accounting check and verify the publication in full
# ==============================================================================

def guarded(adm, work, scheduler, env, execute):
    with adm.decision(work, wait=True) as journal:
        journal.expect("released")
        entry, current = check_execution(adm, journal, scheduler, env)
        adm.require(not current["active"], "Existing controller claim")
        journal.save("admitted", entry=entry)
        state = journal.state

    # The scientific controller uses its own locks. Never retain the supervisor
    # lock while it runs or while streaming the full published products.

    try:
        execute(state)
        current = adm.controller(state)
        index = state["current"]
        adm.require(not current["active"], "Controller did not relinquish its claim")
        adm.check_receipts(state, current, index)
        adm.verify_products(state, current, index, entry["job"])
        pin = current["finished"][index]
    except BaseException as error:
        with adm.decision(work, wait=True) as journal:
            journal.halt(error)
        raise

    with adm.decision(work, wait=True) as journal:
        journal.expect("claimed")
        adm.require(journal.state["entry"] == entry and journal.state["claim_job"] == entry["job"]
                    and adm.controller(state) == current, "Controller state changed after execution")
        journal.save("returned", entry=dict(entry, receipt=pin))


def run_original(adm, work, state):
    adm.site_required()
    root = Path(state["kit"])
    inventory = adm.read(root / "OPS_SHA256SUMS", state["inventory"])
    for line in inventory.decode().splitlines():
        checksum, name = line.split("  ", 1)
        adm.read(root / name, checksum)
    script = root / "operations/remaining.slurm.sh"
    adm.read(script, state["script"])
    env = dict(os.environ, PATH=str(work / "guard-bin") + os.pathsep + os.environ["PATH"])
    subprocess.run(["bash", str(script), "--slots", "1", "--apply"], env=env, cwd=work, check=True)


def accounting(adm, work, scheduler, args):
    """Pass native stdout through unchanged. Never synthesize a success row."""
    array = os.environ["SLURM_ARRAY_JOB_ID"]
    query = ["-XnP", "-j", array, "-o", "JobID,State,ExitCode"]
    pilot = ["-nPX", "-D", "-S", "2026-12-18", "-j"]
    adm.require(args == query or (args[:5] == pilot and len(args) == 8
                and args[5] in ("1366751", "1371608") and args[6:] == query[-2:]),
                "Unexpected accounting request")
    rows = scheduler.call("sacct", *args)
    if args == query:
        claim(adm, work, scheduler, os.environ, rows)
    sys.stdout.write(rows)


# ==============================================================================
#  3. Load the exact admission source bound into the settings command
# ==============================================================================

def main():
    if sys.argv[1:] == ["--help"]:
        print(__doc__)
        return
    work = Path(__file__).resolve().parent
    source = work / "oxygen_admission.py"
    raw = source.read_bytes()
    if len(sys.argv) < 2 or hashlib.sha256(raw).hexdigest() != sys.argv[1]:
        raise ValueError("Changed admission module")
    adm = ModuleType("oxygen_admission")
    exec(compile(raw, str(source), "exec"), vars(adm))
    adm.site_required()
    with adm.ownership(wait=True):
        state = adm.Journal(work).state
        scheduler = adm.Slurm(Path(state["slurm_bin"]))
    if sys.argv[2:3] == ["accounting"]:
        accounting(adm, work, scheduler, sys.argv[3:])
    else:
        adm.require(len(sys.argv) == 2, "Unexpected guard arguments")
        guarded(adm, work, scheduler, os.environ, lambda state: run_original(adm, work, state))


if __name__ == "__main__":
    main()
