#!/usr/bin/env python3
# ==============================================================================
#  Bind controller 07 to one held interface 3 array
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Live operation stays disabled pending review.
#
#  python3 -IB scripts/tools/oxygen_supervised.py --help
#  Use the pinned controller, launcher and private release. Reserve an external
#  attempt before invoking 07. Never release elements from this submission path.
#  Offline checks are in scripts/tools/test_oxygen_admission.py.
# ==============================================================================

"""Supervised remaining groups only. No manual submission or unfiltered fallback."""

import argparse
import os
from pathlib import Path
import pwd
import re
import shlex
import subprocess
import sys
import tempfile
from types import ModuleType

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
import oxygen_admission as adm
from oxygen_reconciliation import Review, link


# ==============================================================================
#  1. Reuse the frozen translation and installation checks in a private module
# ==============================================================================

def reference():
    path = TOOLS / "oxygen_compatibility.py"
    raw = path.read_bytes()
    adm.require(adm.sha(raw) == adm.ADAPTER, "Wrong reference adapter")
    module = ModuleType("reference_adapter")
    module.__file__ = str(path)
    exec(compile(raw, str(path), "exec"), vars(module))
    module.LAUNCHERS = dict(adm.LAUNCHERS)
    return module


def prepare_request(work, base, argv, options, passed, eligible, cluster, slurm, *, scheduler=None):
    """Run under the controller's existing submission locks, before sbatch."""
    root = Path.cwd()
    files = base.check_kit(root)
    script, tail, array, settings = base.translate(argv, None, 1, True)
    adm.require(script == base.REMAINING and tail == ["--slots", "1", "--apply"]
                and re.fullmatch(r"[a-zA-Z0-9_.-]+", cluster), "Expected one-slot controller 07")
    plan = adm.receipt(Path.home() / adm.STATE / "remaining/current.json")["plan"]
    groups = base.groups(array.split("%")[0])
    adm.require(base.digest(plan) == settings["O2_PLAN_SHA256"] and groups == plan["groups"]
                and set(plan["prior"]) == set(map(str, set(range(153)) - {8} - set(groups)))
                and re.fullmatch("[a-f0-9]{32}", plan["token"]), "Incomplete or changed plan")
    labels = {}
    for row in (root / "plan.tsv").read_text().splitlines():
        key, scenario, window, period = row.split("\t")
        labels[key] = [scenario, window, "" if period == "whole" else period]
    resources = base.resources(root, script, passed, eligible)
    partition, = [value.split("=")[1] for value in resources if value.startswith("--partition=")]
    with adm.decision(work) as journal:
        journal.expect("reserved")
        if "restart" in journal.state:
            review = Review(base, scheduler if scheduler is not None else adm.Slurm(slurm), cluster, eligible)
            review.verify_handoff(journal, plan)
        pins = dict(adm.LAUNCHERS)
        for name, expected in pins.items():
            adm.read(work / name, expected)
        for name in ("oxygen_task_guard.py", "oxygen_admission.py"):
            pins[name] = adm.create(work / name, (TOOLS / name).read_bytes())
        guard = str(work / "oxygen_task_guard.py")
        command = ["python3", guard, pins["oxygen_admission.py"]]
        record = dict(environment=base.CORE, command=command, worker_sha256=pins["oxygen_task_guard.py"],
                      settings=settings)
        pins["settings.json"] = adm.create(work / "settings.json", adm.encode(record))
        directory = work / "guard-bin"
        directory.mkdir(mode=0o700)
        proxy = shlex.join(["/usr/bin/python3", "-IB", guard, command[2], "accounting"])
        pins["guard-bin/sacct"] = adm.create(directory / "sacct",
                                           f'#!/bin/sh\nexec {proxy} "$@"\n'.encode(), 0o700)
        adm.sync(work)
        requested = dict(hold=True, array=array, partition=partition, job_name=adm.JOB,
                         environment=base.CORE, receipt_sha256=base.RECEIPT,
                         submit_sha256=pins["submit_slurm.py"], batch_sha256=pins["run_slurm.py"],
                         evidence_sha256=base.NODE_AUDIT, settings_sha256=pins["settings.json"])
        request = [sys.executable, "-EsB", str(work / "submit_slurm.py"), *options, *resources,
                   "--submit-dir", str(root), "--chdir", str(work), "--array", array, "--check-child",
                   "--hold", "--startup-attempt", work.name, "--settings", str(work / "settings.json"),
                   "--settings-sha256", pins["settings.json"], "--submit", "--environment", base.CORE,
                   "--", *command]
        journal.save("submitting", plan_hash=settings["O2_PLAN_SHA256"], groups=groups, labels=labels,
                     cluster=cluster, eligible=eligible, partition=partition, worker=base.WORKER,
                     lock=base.LOCK, inventory=base.INVENTORY, script=files[script], files=pins,
                     requested=requested, kit=str(root), slurm_bin=str(slurm), adapter=adm.ADAPTER,
                     integration=adm.sha(Path(__file__).read_bytes()), request_hash=adm.sha(adm.encode(request)))
        return request


def confirm(work, reply, status):
    with adm.decision(work) as journal:
        journal.expect("submitting")
        match = re.fullmatch(rb"([1-9][0-9]*)(?:;([A-Za-z0-9_.-]+))?\n", reply)
        adm.require(status == 0 and match and (not match[2] or match[2].decode() == journal.state["cluster"]),
                    "Unconfirmed held submission. No retry.")
        array = match[1].decode()
        if "restart" in journal.state:
            adm.require(all(row["array"] != array for row in link(journal)["history"].values()),
                        "Reused array identity")
        journal.save("submitted", array=array)


def arm(work):
    """Only the outer adapter calls this after the original controller exits."""
    with adm.decision(work) as journal:
        journal.expect("submitted")
        current = adm.controller(journal.state)
        adm.require(not current["active"] and not current["finished"] and current["verified"] is False,
                    "Expected a clean, assigned controller")
        adm.check_receipts(journal.state, current)
        adm.verify_starts(journal)
        journal.save("armed")


# ==============================================================================
#  2. Restrict the scheduler path to a single authorized controller process
# ==============================================================================

def relay(work, options, passed, eligible, cluster, slurm):
    adm.site_required()
    adm.require(os.environ.get("OXYGEN_CONTROLLER_PID") == str(os.getppid()), "Wrong controller PID")
    request = prepare_request(Path(work), reference(), sys.argv[1:], options, passed, eligible,
                              cluster, Path(slurm))
    env = dict(HOME=str(Path.home()), PATH=str(Path(sys.argv[0]).parent / "scheduler"), TMPDIR=work)
    reply = subprocess.run(request, env=env, stdout=subprocess.PIPE)
    confirm(Path(work), reply.stdout, reply.returncode)
    sys.stdout.buffer.write(reply.stdout)


def run(args):
    adm.site_required()
    base = reference()
    command, selected = base.controller(args)
    adm.require(args.controller == "07" and selected is None and args.slots == 1
                and args.apply and args.reviewed and args.submit, "Only reviewed one-slot 07 is supported")
    root = Path.home() / base.KIT
    adm.require(Path.home() == Path(pwd.getpwuid(os.getuid()).pw_dir), "Unexpected HOME")
    base.check_kit(root)
    restart = Review(base, adm.Slurm(args.slurm_bin), args.cluster, args.eligible) if args.resume else None
    work = adm.reserve(restart=restart, approval=args.approval, approval_sha256=args.approval_sha256)
    print("Admission attempt", work.name, file=sys.stderr, flush=True)
    os.environ.clear()
    os.environ.update(HOME=str(root.parent), PATH="/usr/local/bin:/usr/bin:/bin", TMPDIR=str(work),
                      OCEAN_PIXI=str(args.pixi), LC_ALL="C.UTF-8", OMP_NUM_THREADS="1",
                      OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    env, options, passed = base.prepare(args, work)
    base.resources(root, base.REMAINING, passed, args.eligible)
    tools = Path(env["CONDA_PREFIX"]) / "bin"
    with tempfile.TemporaryDirectory(dir=work) as directory:
        path = Path(directory)
        base.controller_path(path, tools, args.slurm_bin, None)
        scheduler = path / "scheduler"
        scheduler.mkdir(mode=0o700)
        for name in ("sbatch", "sinfo"):
            base.link_tool(scheduler, args.slurm_bin / name)
        params = (str(work), options, passed, args.eligible, args.cluster, str(args.slurm_bin))
        shim = path / "sbatch"
        shim.write_text(f"#!{sys.executable} -I\nimport sys, runpy\nsys.dont_write_bytecode = True\n"
                        f"runpy.run_path({str(Path(__file__).resolve())!r})['relay'](*{params!r})\n")
        env.update(PATH=directory, PWD=str(root))
        start = 'export OXYGEN_CONTROLLER_PID=$$ && exec bash "$@"'
        subprocess.run([str(tools / "bash"), "-c", start, "oxygen", *command],
                       cwd=root, env=env, check=True)
    arm(work)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.set_defaults(controller="07", groups=None, capacity_reviewed=False)
    for key in ("launchers", "source", "release", "evidence", "pixi", "slurm-bin"):
        parser.add_argument("--" + key, required=True, type=Path)
    parser.add_argument("--cluster", required=True)
    parser.add_argument("--approval", type=Path)
    parser.add_argument("--approval-sha256")
    parser.add_argument("--eligible", action="append", required=True)
    parser.add_argument("--slots", type=int, choices=(1,), default=1)
    for flag in ("apply", "reviewed", "submit", "resume"):
        parser.add_argument("--" + flag, action="store_true")
    args = parser.parse_args()
    if any(not p.is_absolute() for p in vars(args).values() if isinstance(p, Path)):
        parser.error("Use absolute paths")
    os.umask(0o077)
    run(args)


if __name__ == "__main__":
    main()
