#!/usr/bin/env python3
# ==============================================================================
#  Submit and supervise the remaining oxygen groups as one Slurm array
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Keep group 8 outside the array and verify its published products first
#    - Share the pinned worker, slot locks and publication journals
#    - Stop admitting groups after failure, including an interrupted worker
#
#  Usage from the private kit
#    bash 07_submit_remaining.sh --slots 2
#    bash 05_check_progress.sh --live --slots 2
# ==============================================================================

"""One operator launch. The compute tasks never submit or cancel other jobs."""

import argparse
from contextlib import contextmanager
import fcntl
import os
import subprocess
import uuid

import common as c
import manage
from common import b, cp, p, r, require

REFERENCE = 8
GROUPS = tuple(i for i in range(153) if i != REFERENCE)


# ==============================================================================
# Explicit release scope and recovery boundaries
# ==============================================================================


def published(i):
    """Check the release receipt, coverage and the complete set of output keys."""
    report = c.receipt(i)
    c.check_coverage(report, c.HERE / "trial" if i == REFERENCE else None)
    paths = b.targets(p.SB5, b.GROUPS[i])
    require(set(report["outputs"]) == set(paths), f"Incomplete publication for {i}")
    require(not os.path.lexists(c.folder(i) / "workspace.json"), f"Finish cleanup for {i}")
    record = c.folder(i) / "published.json"
    stamps = cp.load(record)["published"]
    for key, path in paths.items():
        # Device identifiers can differ between nodes. Compare inode, size and
        # mtime here. Full content checks run on the compute allocation.
        require(cp.signature(path)[1:4] == stamps[key][0][1:4], f"Changed output {path}")
    return p.sha(record)


def pending():
    """Only schedule clean, unpublished groups. Isolate recovery from new work."""
    require(len(b.GROUPS) == 153 and b.GROUPS[8] == ("ssp585", "2090-2100", ""), "Plan changed")
    selected = []
    prior = {}
    for i in GROUPS:
        state = c.folder(i)
        if os.path.lexists(state):
            require(state.is_dir() and not state.is_symlink(), f"Unsafe state for {i}")
            entries = {f.name for f in state.iterdir()}
            require(
                not entries.intersection(("workspace.json", "publishing.json")),
                f"Review and recover group {i} separately with 04 before continuing",
            )
            if "published.json" in entries:
                prior[str(i)] = published(i)
                continue
            require(not entries - {"pilot.lock"}, f"Review interrupted group {i} with 04")
        selected.append(i)
    return selected, prior


def request(selected, slots):
    """Use the original group indices even for a non-contiguous restart."""
    require(slots in r.SLOT_LIMITS, "Choose one to four slots")
    require(
        selected and selected == sorted(set(selected)) and set(selected) <= set(GROUPS),
        "Invalid remaining groups",
    )
    spans = []
    start = last = selected[0]
    for i in selected[1:] + [None]:
        if i != last + 1:
            spans.append(str(start) if start == last else f"{start}-{last}")
            start = i
        last = i
    return [
        "sbatch",
        "--parsable",
        "--export=ALL",
        "--array=" + ",".join(spans) + f"%{slots}",
        "operations/remaining.slurm.sh",
        "--slots",
        str(slots),
        "--apply",
    ]


@contextmanager
def gate():
    """Serialize admission and receipt updates, never the scientific workers."""
    directory = cp.private_dir(cp.private_dir(c.STATE) / "remaining")
    with (directory / "gate.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield directory / "current.json"


def launch(args):
    selected, prior = pending()
    if not selected:
        published(REFERENCE)
        print("[INFO ] All 153 receipts present. Review final hashes and any failed tasks.")
        return
    cmd = request(selected, args.slots)
    print("[PREVIEW]", len(selected), "groups", *cmd, flush=True)
    if not args.submit:
        return
    require(args.apply and args.reviewed, "Production requires --apply --reviewed --submit")
    require(
        args.slots <= 2 or args.capacity_reviewed,
        "Review measured throughput, quota and headroom before using --capacity-reviewed",
    )
    with manage.launch_lock(), gate() as path:
        previous = cp.load(path) if os.path.lexists(path) else None
        require(not previous or args.resume, "Check the previous array before using --resume")
        require(pending() == (selected, prior), "Group state changed. Review the plan again.")
        reference = published(REFERENCE)
        manage.preflight(selected, args.slots)
        recheck = []
        if previous:
            require(reference == previous["plan"]["reference"], "Published group 8 changed")
            known = {**previous["plan"]["prior"], **previous["finished"]}
            require(
                all(prior.get(i) == digest for i, digest in known.items()),
                "Previously published receipt missing or changed",
            )
            # A worker may have committed its receipt just before interruption.
            # Recheck those files on compute before scheduling new publications.
            recheck = sorted(int(i) for i in prior.keys() - known.keys())
            if not previous["verified"]:
                recheck = sorted(set(recheck) | set(previous["plan"]["recheck"]))
        plan = dict(
            prior=prior,
            recheck=recheck,
            token=uuid.uuid4().hex,
            groups=selected,
            slots=args.slots,
            capacity_reviewed=args.slots > 2 and args.capacity_reviewed,
            reference=reference,
            kit=p.sha(c.ROOT / "OPS_SHA256SUMS"),
            worker=c.PIN,
        )
        if previous:
            cp.save(path.parent / (cp.digest(previous["plan"]) + ".json"), previous)
        # Save intent before sbatch. An ambiguous reply never authorizes a retry.
        state = dict(plan=plan, array=None, verified=False, active={}, finished={}, halted=None)
        cp.save(path, state)
        result = subprocess.run(
            cmd,
            check=True,
            stdout=subprocess.PIPE,
            text=True,
            env=dict(os.environ, O2_BUNDLE_SHA256=c.PIN, O2_PLAN_SHA256=cp.digest(plan)),
        )
        job = result.stdout.strip().split(";", 1)[0]
        require(job.isdecimal(), "Check squeue before resuming. Unknown sbatch reply.")
        state["array"] = job
        cp.save(path, state)
        print("[SUBMITTED]", job, flush=True)


# ==============================================================================
# Admission on a compute node
# ==============================================================================


def authorize(state, i, slots):
    plan = state["plan"]
    env = os.environ
    require(
        state["array"]
        and state["array"] == env["SLURM_ARRAY_JOB_ID"]
        and cp.digest(plan) == env["O2_PLAN_SHA256"]
        and slots == plan["slots"]
        and slots in r.SLOT_LIMITS
        and (slots <= 2 or plan.get("capacity_reviewed") is True)
        and env["SLURM_ARRAY_TASK_COUNT"] == str(len(plan["groups"]))
        and i in GROUPS
        and i in plan["groups"]
        and plan["worker"] == env["O2_BUNDLE_SHA256"] == c.PIN,
        "Wrong or superseded array, group, concurrency or release",
    )
    require(not state["halted"], f"Array stopped. Review {state['halted']}")
    require(str(i) not in state["active"] and str(i) not in state["finished"], "Duplicate task")


def live_claims(directory, state, current):
    """An active marker without its process lock survives a kill or node failure."""
    for other in state["active"]:
        if other == str(current):
            continue
        try:
            with cp.exclusive(cp.private_dir(directory / f"task-{int(other)}")):
                raise RuntimeError(f"Interrupted group {other}. Review before resuming.")
        except BlockingIOError:
            continue


def check_accounting(array):
    """Catch jobs that failed before the Python worker could record a claim."""
    data = p.command("sacct", "-XnP", "-j", array, "-o", "JobID,State,ExitCode")
    found = False
    for line in data.splitlines():
        task_id, status, code = line.split("|")[:3]
        if task_id.startswith(array + "_"):
            found = True
            require(
                status in ("PENDING", "RUNNING", "COMPLETING", "CONFIGURING")
                or (status == "COMPLETED" and code == "0:0"),
                f"Review array task {task_id} {status} {code}",
            )
    require(found, f"No accounting records for array {array}")


def task(args):
    """Run exactly one Slurm-assigned group using the original production checks."""
    i = int(os.environ["SLURM_ARRAY_TASK_ID"])
    job = os.environ["SLURM_JOB_ID"]
    require(args.apply and i in GROUPS, "Only remaining production groups are allowed")
    directory = c.STATE / "remaining"
    with cp.exclusive(cp.private_dir(directory / f"task-{i}")):
        with gate() as path:
            state = cp.load(path)
            authorize(state, i, args.slots)
            # Claim before any slow checks. A hard kill leaves durable evidence.
            state["active"][str(i)] = job
            cp.save(path, state)
            try:
                live_claims(directory, state, i)
                require(len(state["active"]) <= args.slots, "Too many active groups")
                require(p.sha(c.ROOT / "OPS_SHA256SUMS") == state["plan"]["kit"], "Kit changed")
                p.command("sha256sum", "--quiet", "-c", "OPS_SHA256SUMS")
                r.allocation(os.environ, i, p.command("hostname", "-f"), c.ROOT)
                require(published(REFERENCE) == state["plan"]["reference"], "Group 8 changed")
                check_accounting(state["array"])
                manage.check_storage(args.slots)
                if not state["verified"]:
                    # Hash the 38 files once per launch on a compute node before
                    # admitting any worker. No publication can cross this gate.
                    manage.audit([REFERENCE, *state["plan"]["recheck"]], full=True)
                    state["verified"] = True
                    cp.save(path, state)
            except BaseException:
                state["halted"] = dict(index=i, job=job)
                cp.save(path, state)
                raise

        try:
            state_dir = c.folder(i)
            if os.path.lexists(state_dir):
                require(
                    state_dir.is_dir()
                    and not state_dir.is_symlink()
                    and all(x.name == "pilot.lock" for x in state_dir.iterdir()),
                    f"Group {i} changed after submission",
                )
            r.run(
                argparse.Namespace(
                    index=i,
                    slots=args.slots,
                    apply=True,
                    capacity_reviewed=state["plan"]["capacity_reviewed"],
                )
            )
            digest = published(i)
            manage.audit([i], full=True)
        except BaseException:
            with gate() as path:
                state = cp.load(path)
                if state["array"] == os.environ["SLURM_ARRAY_JOB_ID"]:
                    state["halted"] = dict(index=i, job=job)
                    cp.save(path, state)
            raise
        with gate() as path:
            state = cp.load(path)
            require(state["array"] == os.environ["SLURM_ARRAY_JOB_ID"], "Array changed")
            require(state["active"].pop(str(i)) == job, "Task identity changed")
            state["finished"][str(i)] = digest
            cp.save(path, state)
            print("[PASS ]", i, len(state["finished"]), "of", len(state["plan"]["groups"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=("launch", "task"))
    parser.add_argument("--slots", type=int, choices=r.SLOT_LIMITS, default=1)
    parser.add_argument(
        "--capacity-reviewed",
        action="store_true",
        help="Confirm measured two-slot I/O and resources for the higher slot count",
    )
    for name in ("apply", "reviewed", "submit", "resume"):
        parser.add_argument("--" + name, action="store_true")
    args = parser.parse_args()
    if args.action == "launch":
        launch(args)
    else:
        task(args)


if __name__ == "__main__":
    main()
