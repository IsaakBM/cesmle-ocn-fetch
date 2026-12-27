#!/usr/bin/env python3
# ==============================================================================
#  Check, schedule and monitor the production oxygen rebuild
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Check both filesystems, pilot records and the release package
#    - Submit bounded arrays only after explicit operator approval
#    - Report incomplete groups, retained scratch and measured throughput
#
#  Usage from the private release directory
#    python3 operations/manage.py --help
#    python3 operations/manage.py progress
# ==============================================================================

"""Manual Slurm operations. Preview is the default for every submission."""

import argparse
import datetime as dt
from collections import Counter
from pathlib import Path
import os
import shutil
import subprocess
import statistics

from common import (
    ROOT,
    HERE,
    STATE,
    PIN,
    KIT_NAME,
    b,
    cp,
    r,
    p,
    require,
    indices,
    folder,
    receipt,
    check_coverage,
)

# ==============================================================================
# Cluster and storage checks
# ==============================================================================


def health(slots):
    """Fail closed on unavailable accounting, stale mounts or invisible input trees."""
    require(
        Path.cwd().resolve() == ROOT
        and ROOT.parent == Path.home().resolve()
        and ROOT.name == KIT_NAME
        and not ROOT.stat().st_mode & 0o077,
        "Use the private home bundle",
    )
    require(__debug__ and cp.digest(r.code(ROOT)) == PIN, "Wrong bundle")
    tools = ("squeue", "sacct", "sbatch", "bash", "cdo", "rsync", "sha256sum", "findmnt")
    missing = [tool for tool in tools if not shutil.which(tool)]
    require(not missing, "Missing tools on this node: " + ", ".join(missing))
    p.command("cdo", "-V")
    p.command("sha256sum", "--quiet", "-c", "OPS_SHA256SUMS")
    accounting = r.recovery.accounting(r.PILOT_JOB)
    r.verify_pilot(r.PILOT, r.PILOT_JOB, r.PILOT_PIN, r.code(ROOT), accounting)
    print("[INFO ] Pilot records verified. Checking host", p.command("hostname", "-f"))
    print(p.command("sinfo", "-N", "-p", "grit_nodes", "-o", "%N %T %C %m %e"))
    queue = p.command("squeue", "-rh", "-u", p.command("id", "-un"), "-o", "%i|%j|%T|%N")
    print("[INFO ] Active allocations", queue or "none")
    check_storage(slots)
    print("[INFO ] Inspect quotas, idle CPUs and free memory before submitting.")
    return queue


def check_storage(slots):
    """Verify both mounts and available capacity on the executing node."""
    require(slots in r.SLOT_LIMITS, "Invalid storage budget")
    scratch = p.SCRATCH / p.command("id", "-un")
    for mount in (p.SB5, scratch):
        print(p.command("df", "-hT", str(mount)))
    for d in (
        "ocean_downscaling_products/future",
        "ipcc_esgf/monthly_1deg",
        "downscaled",
        "reanalysis",
    ):
        r.check_sb5_mount(p.SB5 / d)
    require(
        shutil.disk_usage(p.scratch_root()).free >= slots * 224 * p.GIB,
        "Insufficient BeeGFS headroom",
    )
    require(shutil.disk_usage(p.SB5).free > slots * 32 * p.GIB, "Check SB5 free space")


# ==============================================================================
# Release checks and bounded scheduling
# ==============================================================================


def audit(selected, full=False):
    for i in selected:
        published = (folder(i) / "published.json").exists()
        report = receipt(i, published)
        check_coverage(report, HERE / "trial" if i == 8 else None)
        if full:
            require(published, "No published files to rehash")
            for key, path in b.targets(p.SB5, b.GROUPS[i]).items():
                require(p.sha(path) == report["outputs"][key], f"Changed output {path}")
        print(
            "[PASS ]",
            i,
            *b.GROUPS[i],
            "published" if published else "validation only",
            "job",
            report["job"],
        )


def request(selected, slots, apply):
    require(
        slots in (1, 2) and selected and len(selected) <= 12,
        "Choose 1 to 12 groups and at most two slots",
    )
    require(apply or len(selected) <= slots, "Too many validation-only workspaces")
    return [
        "sbatch",
        "--parsable",
        "--export=ALL",
        "--array=" + ",".join(map(str, selected)) + f"%{slots}",
        "rebuild.slurm.sh",
        "--slots",
        str(slots),
    ] + (["--apply"] if apply else [])


def launch_lock():
    """Serialize queue inspection and submission across both local entry points."""
    return cp.exclusive(cp.private_dir(cp.private_dir(STATE) / "submission"))


def submit(args):
    chosen = indices(args.groups)
    cmd = request(chosen, args.slots, args.apply)
    print("[PREVIEW]", *cmd, flush=True)
    if not args.submit:
        return
    require(
        args.reviewed, "Confirm resources, quota and absence of competing writers with --reviewed"
    )
    with launch_lock():
        preflight(chosen, args.slots, args.apply)
        # No retries. A lost response must be reconciled against squeue first.
        subprocess.run(cmd, env=dict(os.environ, O2_BUNDLE_SHA256=PIN), check=True)


def preflight(chosen, slots, apply=True):
    """Apply the same health, approval boundary and input checks to both launchers."""
    queue = health(slots)
    require("|o2-rebuild|" not in queue, "Another oxygen array is active")
    if chosen != [8]:
        require(8 not in chosen, "Run group 8 separately")
        check_coverage(receipt(8), HERE / "trial")
    elif apply and not (folder(8) / "publishing.json").exists():
        check_coverage(receipt(8, False), HERE / "trial")
    retained = {int(x.parent.name.split("-")[-1]) for x in STATE.glob("group-*/workspace.json")}
    # A stopped four-slot array may leave four workspaces. Recover each
    # individually without increasing the number of retained workspaces.
    recovering = apply and slots == 1 and len(chosen) == 1 and chosen[0] in retained
    require(
        recovering
        or (
            len(retained - set(chosen)) + slots <= max(2, slots)
            and not (len(chosen) > slots and retained)
        ),
        "Resume retained groups separately first",
    )
    for i in chosen:
        state = folder(i)
        require(
            not (state / "published.json").exists()
            or (state / "publishing.json").exists()
            or (apply and (state / "workspace.json").exists()),
            f"Group {i} already published",
        )
        require(apply or not (state / "publishing.json").exists(), "Recovery requires --apply")
        for model in b.MODELS:
            for src in p.inputs((model, *b.GROUPS[i])).values():
                require(src.is_file() and src.stat().st_size > 0, str(src))


# ==============================================================================
# Local receipts and optional live Slurm accounting
# ==============================================================================


def progress(live, slots):
    counts = Counter()
    held = []
    for i, group in enumerate(b.GROUPS):
        name, job = r.recorded(folder(i), group)
        if name in ("published", "validated"):
            check_coverage(receipt(i, name == "published"))
        counts[name] += 1
        if (folder(i) / "workspace.json").exists():
            held.append((i, cp.load(folder(i) / "workspace.json")["path"]))
        if name not in ("published", "unstarted"):
            print(i, *group, name, job)
    done = counts["published"]
    print(f"[INFO ] {done}/153 published ({done / 153:.1%})", dict(counts))
    for item in held:
        print("[KEEP ] Private scratch", *item)
    run = STATE / "remaining/current.json"
    if os.path.lexists(run):
        state = cp.load(run)
        plan = state["plan"]
        slots = plan["slots"]
        print(
            "[ARRAY]",
            state["array"],
            "slots",
            slots,
            "verified",
            len(state["finished"]),
            "of",
            len(plan["groups"]),
            "claims",
            state["active"],
        )
        if not state["array"]:
            print("[REVIEW] Submission unconfirmed. Check squeue before resuming.")
        if state["halted"]:
            print("[STOP ] Review array and logs before resuming", state["halted"])
    if not live:
        return
    print(p.command("squeue", "-rh", "-u", p.command("id", "-un"), "-o", "%i|%j|%T|%N"))
    print(p.command("df", "-hT", str(p.SB5), str(p.SCRATCH)))
    jobs = sorted(
        {
            x.stem.split("-")[-2]
            for x in ROOT.glob("o2-rebuild-*-*.log")
            if x.stem.split("-")[-2].isdigit()
        },
        key=int,
    )
    times = []
    published_jobs = {
        str(receipt(i)["job"])
        for i in range(len(b.GROUPS))
        if (folder(i) / "published.json").exists() and not (folder(i) / "publishing.json").exists()
    }
    last = {}
    for pos in range(0, len(jobs), 30):
        data = p.command(
            "sacct",
            "-XnP",
            "-j",
            ",".join(jobs[pos : pos + 30]),
            "-o",
            "JobID,State,ElapsedRaw,JobIDRaw",
        )
        for line in data.splitlines():
            job, state, elapsed, raw = line.split("|")[:4]
            array, _, idx = job.partition("_")
            if idx.isdigit() and int(idx) < len(b.GROUPS):
                i = int(idx)
                last[i] = max(last.get(i, (-1, "")), (int(array), state))
                if state == "COMPLETED" and raw in published_jobs and elapsed.isdigit():
                    times.append(int(elapsed))
    for i, (_, state) in sorted(last.items()):
        if (
            state not in ("COMPLETED", "RUNNING", "PENDING")
            and not (folder(i) / "published.json").exists()
        ):
            print("[REVIEW] Retry candidate after checking logs", i, state)
    if times and done < 153:
        estimate = statistics.median(times) * (153 - done) / slots
        print(
            "[INFO ] Approximate finish UTC",
            dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=estimate),
            "using",
            len(times),
            "completed tasks, excluding queue time and exports",
        )


# ==============================================================================
# Command-line interface
# ==============================================================================


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    for name in ("check", "progress", "submit", "verify"):
        parser = sub.add_parser(name, allow_abbrev=False)
        if name != "verify":
            choices = (1, 2) if name == "submit" else r.SLOT_LIMITS
            parser.add_argument("--slots", type=int, choices=choices, default=1)
        if name in ("submit", "verify"):
            parser.add_argument("groups", help="Plan indices, e.g. 8 or 0-3,6")
        if name == "submit":
            for option in ("apply", "reviewed", "submit"):
                parser.add_argument("--" + option, action="store_true")
        elif name == "verify":
            parser.add_argument("--rehash", action="store_true")
        elif name == "progress":
            parser.add_argument("--live", action="store_true")
    a = cli.parse_args()
    if a.action == "check":
        health(a.slots)
    elif a.action == "submit":
        submit(a)
    elif a.action == "progress":
        progress(a.live, a.slots)
    else:
        audit(indices(a.groups), a.rehash)


if __name__ == "__main__":
    main()
