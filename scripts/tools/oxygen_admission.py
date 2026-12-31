#!/usr/bin/env python3
# ==============================================================================
#  Supervise one held oxygen array without modifying scientific state
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Site validation and human review are pending.
#
#  python3 -IB scripts/tools/oxygen_admission.py --help
#  Read pinned code, controller receipts and scheduler observations. Append
#  private decisions under HOME. A release is a separate, gated site action.
#  See docs/oxygen_admission.md for offline execution and failure semantics.
# ==============================================================================

"""Require positive reconciliation of one execution before issuing another."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import stat
import subprocess
import time


# ==============================================================================
#  1. Protect control records and hash complete files, including large products
# ==============================================================================

LAUNCHERS = {
    "submit_slurm.py": "2fb6964d9a47e52e4cb46bd628b0c2d0ac61ad9f0fc5a1fa4524631fee395a83",
    "run_slurm.py": "dc612201fc72c5b435a36c02fc35e0cff9a27dfef00ad9d544c96e8f5b0681b8",
}
ADAPTER = "00b7e55b36f9d1b9b612730ccbfa30690044fab8a5ea51894f208809eed6aeb0"
JOB = "o2-rebuild"
STATE = ".oxygen-rebuild"
REGISTRY = ".oxygen-admission"
EXIT_OK = "0:0"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def site_required():
    """No command-line or environment override for absent cross-node evidence."""
    raise RuntimeError("Live operation blocked pending cross-node locking and durability review")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False).encode()


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "Duplicate record field")
    return result


def private(path):
    info = path.lstat()
    require(path.is_absolute() and path.resolve(strict=True) == path
            and stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
            and not info.st_mode & 0o077, f"Unsafe directory {path}")


def read(path, expected=None, *, product=False):
    """Return verified control bytes or the streamed digest of a published file."""
    require(path.is_absolute() and path.resolve(strict=True) == path, f"Redirected path {path}")
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode), f"Expected a regular file {path}")
    if not product:
        require(info.st_uid == os.getuid() and not info.st_mode & 0o077 and info.st_nlink == 1,
                f"Unsafe private file {path}")
    with path.open("rb") as stream:
        require(os.path.samestat(info, os.fstat(stream.fileno())), "File changed before read")
        if product:
            checksum = hashlib.sha256()
            for block in iter(lambda: stream.read(4 * 1024**2), b""):
                checksum.update(block)
            actual = checksum.hexdigest()
        else:
            raw = stream.read()
            actual = sha(raw)
        for after in (os.fstat(stream.fileno()), path.lstat()):
            require(os.path.samestat(info, after) and info.st_size == after.st_size
                    and info.st_mtime_ns == after.st_mtime_ns and info.st_ctime_ns == after.st_ctime_ns,
                    f"Changed while reading {path}")
    require(expected is None or actual == expected, f"Content mismatch {path}")
    return actual if product else raw


def receipt(path, expected=None):
    record = json.loads(read(path, expected), object_pairs_hook=unique)
    require(set(record) == {"record", "sha256"} and sha(encode(record["record"])) == record["sha256"],
            f"Damaged receipt {path}")
    return record["record"]


def sync(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def create(path, raw, mode=0o600):
    """Exclusive, single-use names. A torn record blocks subsequent decisions."""
    private(path.parent)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    sync(path.parent)
    read(path, sha(raw))
    return sha(raw)


def replace_record(path, value):
    """Keep a separate durable pointer so a missing journal suffix cannot replay."""
    pending = path.with_suffix(".pending")
    checksum = create(pending, encode(value))
    os.replace(pending, path)
    sync(path.parent)
    read(path, checksum)


def registry():
    return Path.home().resolve(strict=True) / REGISTRY


@contextmanager
def ownership(wait=False):
    """One lock domain for every launch, resume, guard and supervisor decision."""
    root = registry()
    root.mkdir(mode=0o700, exist_ok=True)
    private(root)
    sync(root.parent)
    path = root / "owner.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and info.st_nlink == 1 and not info.st_mode & 0o077, "Unsafe supervisor lock")
        fcntl.flock(fd, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        require(os.path.samestat(info, path.lstat()), "Replaced supervisor lock")
        sync(root)
        yield root
    finally:
        os.close(fd)


# ==============================================================================
#  2. Keep a checksummed sequence of decisions outside the immutable controller
# ==============================================================================

class Journal:
    def __init__(self, work, *, fresh=False):
        private(work)
        require(work.parent == registry() and re.fullmatch("[0-9a-f]{32}", work.name),
                "Unexpected attempt location")
        self.work = work
        self.events = work / "events"
        private(self.events)
        self.state = {}
        self.head = None
        self.count = 0
        self.tip = work / "tip.json"
        require(not os.path.lexists(work / "tip.pending"), "Interrupted admission decision")
        for path in sorted(self.events.iterdir()):
            require(path == self.next_path(), "Missing or unexpected event")
            raw = read(path)
            item = json.loads(raw, object_pairs_hook=unique)
            event = item["record"]
            require(sha(encode(event)) == item["sha256"] and event["previous"] == self.head
                    and event["attempt"] == work.name and event["sequence"] == self.count,
                    "Broken admission history")
            self.state.update(event["changes"])
            self.head = sha(raw)
            self.count += 1
        if fresh:
            require(self.count == 0 and not os.path.lexists(self.tip), "Existing admission attempt")
        else:
            require(self.count and read(self.tip) == encode([self.count, self.head]),
                    "Incomplete admission history")

    def next_path(self):
        return self.events / f"{self.count:06d}.json"

    def save(self, phase, **values):
        changes = dict(values, phase=phase)
        event = dict(sequence=self.count, previous=self.head, attempt=self.work.name,
                     utc=datetime.now(timezone.utc).isoformat(), changes=changes)
        raw = encode(dict(record=event, sha256=sha(encode(event))))
        self.head = create(self.next_path(), raw)
        self.count += 1
        replace_record(self.tip, [self.count, self.head])
        self.state.update(changes)

    def expect(self, *phases):
        require(self.state.get("phase") in phases, "Unresolved, stale or duplicate admission")

    def halt(self, error):
        if self.state.get("phase") not in ("halted", "complete"):
            self.save("halted", reason=f"{type(error).__name__} — {error}")


def begin(root, name, **links):
    """Install a reservation while the caller holds ownership."""
    work = root / name
    work.mkdir(mode=0o700)
    (work / "events").mkdir(mode=0o700)
    sync(work)
    sync(root)
    Journal(work, fresh=True).save("reserved", done={}, current=None, **links)
    replace_record(root / "active.json", work.name)
    return work


def reserve(*, restart=None, approval=None, approval_sha256=None):
    if restart is not None:
        return restart.reserve(approval, approval_sha256)
    require(approval is None and approval_sha256 is None, "Unexpected restart approval")
    with ownership() as root:
        owner = root / "active.json"
        for path in root.iterdir():
            if path.name not in ("owner.lock", "active.json"):
                require(os.path.lexists(owner) and not path.name.startswith("restart-"),
                        "Previous reservation needs independent reconciliation")
                Journal(path).expect("complete")
        if os.path.lexists(owner):
            previous = json.loads(read(owner))
            require(re.fullmatch("[a-f0-9]{32}", previous), "Invalid previous attempt")
            last = Journal(root / previous).state
            current = controller(last)
            require(not current["active"], "Unresolved prior claim")
            check_receipts(last, current)
        else:
            remaining = Path.home() / STATE / "remaining"
            require(not os.path.lexists(remaining / "current.json")
                    and not any(remaining.glob("*.json"))
                    and not any(remaining.glob("task-*")),
                    "Previous array needs independent reconciliation")
        return begin(root, secrets.token_hex(16))


@contextmanager
def decision(work, *, wait=False):
    with ownership(wait) as root:
        require(read(root / "active.json") == encode(work.name)
                and not os.path.lexists(root / "active.pending"), "Superseded supervisor attempt")
        journal = Journal(work)
        if "restart" in journal.state:
            ref = journal.state["restart"]
            require(re.fullmatch("[0-9a-f]{64}", ref["plan"]), "Invalid restart plan")
            read(root / ("restart-" + ref["plan"] + ".json"), ref["sha256"])
        if "plan_hash" in journal.state:
            require(not os.path.lexists(root / ("restart-" + journal.state["plan_hash"] + ".json")),
                    "Closed supervisor attempt")
        try:
            yield journal
        except BaseException as error:
            journal.halt(error)
            raise


def controller(state):
    current = receipt(Path.home() / STATE / "remaining/current.json")
    require(current["array"] == state["array"] and current["halted"] is None
            and sha(encode(current["plan"])) == state["plan_hash"]
            and current["plan"]["groups"] == state["groups"]
            and current["plan"]["slots"] == 1, "Wrong, halted or superseded controller")
    return current


def check_receipts(state, current, finishing=None):
    done = {key: entry["receipt"] for key, entry in state["done"].items()}
    if finishing is not None:
        done[finishing] = current["finished"][finishing]
    require(current["finished"] == done and (not done or current["verified"] is True),
            "Unverified or unexpected controller completion")
    prior = {**current["plan"]["prior"], "8": current["plan"]["reference"]}
    for index, pin in {**prior, **done}.items():
        require(isinstance(pin, str) and re.fullmatch("[0-9a-f]{64}", pin), "Invalid receipt pin")
        folder = Path.home() / STATE / f"group-{int(index):03d}"
        require(not any(os.path.lexists(folder / name) for name in ("workspace.json", "publishing.json")),
                "Unfinished publication or cleanup")
        receipt(folder / "published.json", pin)


def verify_products(state, current, index, job):
    """Check all 38 outputs once after the original audit, on the allocated node."""
    path = Path.home() / STATE / f"group-{int(index):03d}/published.json"
    saved = receipt(path, current["finished"][index])
    report = saved["report"]
    targets = saved["targets"]
    require(report["job"] == job and report["code"] == state["worker"]
            and report["group"] == state["labels"][index]
            and len(targets) == len(set(targets.values())) == 38
            and targets.keys() == saved["published"].keys() == report["outputs"].keys(),
            "Wrong scientific publication")
    for name, value in targets.items():
        target = Path(value)
        stamp, expected = saved["published"][name]
        info = target.lstat()
        require(isinstance(expected, str) and re.fullmatch("[0-9a-f]{64}", expected)
                and expected == report["outputs"][name]
                and stamp[1:] == [info.st_ino, info.st_size, info.st_mtime_ns],
                "Published identity changed")
        read(target, expected, product=True)
    receipt(path, current["finished"][index])


# ==============================================================================
#  3. Obtain independent, expanded queue and allocation observations
# ==============================================================================

class Slurm:
    def __init__(self, directory):
        site_required()
        self.directory = directory

    def call(self, name, *args):
        env = dict(PATH="/usr/local/bin:/usr/bin:/bin", HOME=str(Path.home()), LC_ALL="C")
        return subprocess.run([str(self.directory / name), *args], check=True, env=env,
                              capture_output=True, text=True, timeout=15).stdout

    def snapshot(self, array):
        queue = self.call("squeue", "--local", "-rh", "-u", pwd.getpwuid(os.getuid()).pw_name,
                          "-n", JOB, "-o", "%F|%K|%T|%r|%N|%j|%P")
        accounts = self.call("sacct", "--local", "--array", "--duplicates", "-XnP", "-j", array,
                             "-o", "JobID,JobIDRaw,State,ExitCode,Cluster,NodeList,Restarts,JobName,Partition")
        return queue, accounts

    def release(self, array, index):
        site_required()
        reply = self.call("scontrol", "release", f"{array}_{index}")
        require(not reply.strip(), "Ambiguous release response")


def observe(journal, scheduler):
    state = journal.state
    array = state["array"]
    queue, accounts = scheduler.snapshot(array)
    sample = dict(queue=queue, accounting=accounts)
    if state.get("sample") != sample:
        journal.save(state["phase"], sample=sample)
    planned = set(map(str, state["groups"]))
    waiting = planned - state["done"].keys() - {state["current"]}
    live, history = {}, {}
    for line in queue.splitlines():
        parent, index, status, reason, node, name, partition = line.split("|")
        require(parent == array and index in planned and index not in live
                and name == JOB and partition == state["partition"], "Unexpected queue identity")
        live[index] = (status, reason, node)
    for line in accounts.splitlines():
        key, job, status, code, cluster, node, restarts, name, partition = line.split("|")
        parent, _, index = key.partition("_")
        require(parent == array and index in planned and index not in history
                and name == JOB and cluster == state["cluster"] and partition == state["partition"]
                and restarts == "0" and code == EXIT_OK
                and status in ("PENDING", "CONFIGURING", "RUNNING", "COMPLETING", "COMPLETED"),
                "Conflicting, failed or unidentified accounting row")
        history[index] = (status, job, node)
    for index in waiting:
        require(live.get(index, ())[:2] == ("PENDING", "JobHeldUser")
                and (index not in history or history[index][0] == "PENDING"),
                "Missing user hold or unexpected execution")
    for index, done in state["done"].items():
        require(index not in live and history.get(index) == ("COMPLETED", done["job"], done["node"]),
                "Previous success no longer confirmed")
    index = state["current"]
    if index in live:
        require(live[index][0] in ("PENDING", "CONFIGURING", "RUNNING", "COMPLETING")
                and history.get(index, (None,))[0] != "COMPLETED", "Contradictory scheduler state")
    entry = state.get("entry")
    if entry and index in history:
        require(history[index][1:] == (entry["job"], entry["node"]),
                "Allocation changed after admission")
    return live.get(index), history.get(index)


# ==============================================================================
#  4. Bind each execution to the reviewed interface 3 evidence
# ==============================================================================

def check_files(journal):
    for name, checksum in journal.state["files"].items():
        read(journal.work / name, checksum)


def check_early_failure(journal):
    """Positive failure evidence can stop an attempt even while accounting lags."""
    known = {entry["startup_id"] for entry in journal.state["done"].values()}
    new = [path for path in journal.work.iterdir()
           if path.name.startswith("slurm-") and path.name not in known]
    require(len(new) <= 1, "Unexpected concurrent startup")
    if not new:
        return
    private(new[0])
    report = new[0] / "preflight.json"
    if os.path.lexists(report):
        # The launcher writes this report in place. A partial report can
        # never establish success. The guard requires a complete linked pair.

        try:
            status = json.loads(read(report), object_pairs_hook=unique)["status"]
        except json.JSONDecodeError:
            return
        require(status == "passed", "Observed failed launcher preflight")


def verify_starts(journal, output=None):
    state = journal.state
    work = journal.work
    known = {entry["startup_id"]: entry for entry in state["done"].values()}
    if output is not None:
        private(output)
        require(output.parent == work and output.name not in known, "Wrong startup location")
    expected = set(known) | ({output.name} if output else set())
    require({path.name for path in work.iterdir() if path.name.startswith("slurm-")} == expected,
            "Missing, duplicate or unexplained task startup")
    for key, entry in known.items():
        read(work / key / "startup.json", entry["startup"])
        read(work / key / "preflight.json", entry["preflight"])
    if output is None:
        return

    raw = read(output / "startup.json")
    report = read(output / "preflight.json")
    start = json.loads(raw, object_pairs_hook=unique)
    check = json.loads(report, object_pairs_hook=unique)
    job, node = start["job"], start["allocated_node"]
    require(re.fullmatch("[1-9][0-9]*", job) and job not in {v["job"] for v in known.values()}
            and output.name.startswith(f"slurm-{job}-") and node in state["eligible"]
            and start["host"] in (node, node.split(".")[0]), "Wrong task allocation")
    common = dict(launcher_interface=3, startup_id=output.name, array_job=state["array"],
                  array_task=state["current"], job=job, job_name=JOB, partition=state["partition"],
                  batch_sha256=LAUNCHERS["run_slurm.py"], allocated_node=node, host=start["host"])
    request = state["requested"]
    early = dict(common, schema=1, event="startup", attempt_id=work.name, requested=request,
                 cluster=state["cluster"], array_task_count=str(len(state["groups"])), node_count="1")
    require(all(start.get(k) == v for k, v in early.items())
            and start["restart_count"] in (None, "0") and int(start["cpus_per_task"]) >= 2
            and int(start["mem_per_node"]) >= 524288, "Wrong launcher startup")
    ready = dict(common, status="passed", startup_sha256=sha(raw), startup_attempt=work.name,
                 array=request["array"], submit_sha256=request["submit_sha256"],
                 receipt_sha256=request["receipt_sha256"], settings_sha256=request["settings_sha256"],
                 evidence_sha256=request["evidence_sha256"], worker_sha256=state["files"]["oxygen_task_guard.py"],
                 submit_dir=state["kit"], cwd=str(work), lock_sha256=state["lock"])
    require(all(check.get(k) == v for k, v in ready.items())
            and check["environments"]["ocean-core"]["restricted_child"]["numpy_check"] == "passed",
            "Missing or mismatched launcher preflight")
    return dict(job=job, node=node, startup_id=output.name, startup=sha(raw), preflight=sha(report))


def tick(work, scheduler, index=None):
    """Perform at most one release. Never repeat an uncertain scheduler action."""
    with decision(work) as journal:
        state = journal.state
        journal.expect("armed", "released", "admitted", "claimed", "returned", "reconciled", "complete")
        if state["phase"] == "complete":
            return "complete"
        check_files(journal)
        current = controller(state)
        active = state["current"]
        live, history = observe(journal, scheduler)
        if active is not None:
            require(index is None, "Cannot issue another release")
            if current["active"]:
                require(state["phase"] in ("admitted", "claimed")
                        and current["active"] == {active: state["entry"]["job"]},
                        "Unexpected controller claim")
            if state["phase"] != "returned":
                check_early_failure(journal)
                require(not history or history[0] != "COMPLETED", "Terminal task without guarded exit")
                return "unresolved"
            entry = state["entry"]
            require(not current["active"], "Controller still active")
            check_receipts(state, current, active)
            require(current["finished"][active] == entry["receipt"], "Publication changed after exit")
            evidence = verify_starts(journal, work / entry["startup_id"])
            require(dict(evidence, receipt=entry["receipt"]) == entry, "Execution evidence changed")
            if live or not history or history[0] != "COMPLETED":
                return "unresolved"
            require(history == ("COMPLETED", entry["job"], entry["node"]), "Wrong terminal allocation")
            done = {**state["done"], active: entry}
            phase = "complete" if len(done) == len(state["groups"]) else "reconciled"
            journal.save(phase, current=None, done=done, entry=None)
            return phase

        require(not current["active"], "Orphaned controller claim")
        check_receipts(state, current)
        verify_starts(journal)
        remaining = [str(i) for i in state["groups"] if str(i) not in state["done"]]
        choice = str(index) if index is not None else remaining[0]
        require(choice in remaining, "Unexpected release index")
        journal.save("release_intent", current=choice)
        scheduler.release(state["array"], choice)
        journal.save("released")
        return "released"


def supervise(work, scheduler, polls):
    """Bound the polling loop. A timeout leaves every obligation in place."""
    for _ in range(polls):
        phase = tick(work, scheduler)
        if phase == "complete":
            return
        time.sleep(60)
    raise TimeoutError("Monitoring limit reached. Reconcile the outstanding attempt.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("attempt")
    parser.add_argument("--polls", type=int, default=60)
    args = parser.parse_args()
    site_required()
    require(re.fullmatch("[0-9a-f]{32}", args.attempt) and args.polls > 0, "Invalid attempt or limit")
    work = registry() / args.attempt
    with ownership():
        state = Journal(work).state
        require(sha(Path(__file__).read_bytes()) == state["files"]["oxygen_admission.py"],
                "Run the same supervisor version used at submission")
        directory = Path(state["slurm_bin"])
    supervise(work, Slurm(directory), args.polls)


if __name__ == "__main__":
    main()
