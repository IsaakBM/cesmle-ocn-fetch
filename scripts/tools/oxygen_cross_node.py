#!/usr/bin/env python3
# ==============================================================================
#  Exercise oxygen admission across two isolated filesystem clients
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Synthetic diagnostics only.
#
#  python3 -IB scripts/tools/oxygen_cross_node.py
#  No arguments or installed kit. The local driver uses two independent
#  processes and three private disposable directories. It prints JSON.
#  No scheduler, real approval, scientific worker or recovery path is used.
# ==============================================================================

"""Step 18E.3A. A local rehearsal cannot establish cross-node behavior."""

from contextlib import contextmanager
from dataclasses import dataclass
import json
import multiprocessing
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
import time
from types import ModuleType, SimpleNamespace
from unittest.mock import patch


# ==============================================================================
#  1. Load the two verified libraries in memory and isolate all state
# ==============================================================================

PINS = {
    "oxygen_admission": "4e691a3ca73a08d1e2528169b7343152dd656bebac5b116149bb46a1fce03b13",
    "oxygen_reconciliation": "46273238f628ff9096c6a62254b5a424cdf51a4fb86e0774fca583c0c15e5d62",
}


def library(name, dependencies):
    import hashlib
    path = Path(__file__).resolve().with_name(name + ".py")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PINS[name]:
        raise ValueError("Unreviewed diagnostic dependency " + name)
    module = ModuleType(name)
    module.__file__ = str(path)
    with patch.dict(sys.modules, dependencies):
        exec(compile(raw, str(path), "exec"), vars(module))
    return module


adm = library("oxygen_admission", {})
rec = library("oxygen_reconciliation", {"oxygen_admission": adm})
require = adm.require
SPAWN = multiprocessing.get_context("spawn")
STORES = ("home", "scratch", "sb5-tmp")
LOCKS = ("submission/pilot.lock", "remaining/gate.lock", "remaining/task-2/pilot.lock",
         "group-008/pilot.lock", "slot-0/pilot.lock")
STOPPED = 73


def offline_only(args):
    require(not args and not any(k.startswith(("SLURM_", "SBATCH_", "O2_", "OXYGEN_"))
                                 for k in os.environ), "Local rehearsal only, no arguments or job settings")


@contextmanager
def rejected(reason):
    try:
        yield
    except ValueError as error:
        if reason not in str(error):
            raise
    else:
        raise AssertionError("Expected rejection for " + reason)


@dataclass(frozen=True)
class Run:
    nonce: str
    roots: tuple

    def validate(self):
        require(re.fullmatch("[a-f0-9]{32}", self.nonce) and len(self.roots) == len(STORES),
                "Invalid diagnostic layout")
        for root, store in zip(self.roots, STORES):
            adm.private(root)
            require(root.name == f"probe-{self.nonce}-{store}", "Unexpected diagnostic root")
            adm.read(root / "fixture", rec.digest([self.nonce, store]))

    @contextmanager
    def home(self, case):
        require(case in ("race", "interrupted", "monitor"), "Unknown fixture")
        self.validate()
        home = self.roots[0] / case
        adm.private(home)
        with patch.dict(os.environ, {"HOME": str(home)}, clear=True):
            require(Path.home() == home and adm.registry().parent == home, "Home isolation failed")
            yield home

    def signal(self, name, value=True):
        # Only control messages are polled. Read evidence once on receipt.
        path = self.roots[0] / (name + ".json")
        require(not os.path.lexists(path), "Duplicate synchronization signal")
        adm.replace_record(path, [self.nonce, name, value])

    def wait(self, name, timeout=12):
        path = self.roots[0] / (name + ".json")
        deadline = time.monotonic() + timeout
        while not os.path.lexists(path):
            if os.path.lexists(self.roots[0] / "abort.json"):
                raise RuntimeError("Peer stopped")
            if time.monotonic() >= deadline:
                raise TimeoutError("Missing peer signal " + name)
            time.sleep(0.02)
        nonce, phase, value = json.loads(adm.read(path))
        require((nonce, phase) == (self.nonce, name), "Stale peer signal")
        return value


def envelope(record):
    return adm.encode(dict(record=record, sha256=rec.digest(record)))


# ==============================================================================
#  2. Stand in for a closed legacy array and a private 38-file reference
# ==============================================================================

class Synthetic:
    WORKER = adm.sha(b"synthetic-worker")
    INVENTORY = adm.sha(b"synthetic-inventory")
    GROUPS = [("synthetic", str(i), "") for i in range(153)]

    def __init__(self, home):
        self.p = SimpleNamespace(SB5=home / "tiny-products")

    def targets(self, root, group):
        require(root == self.p.SB5 and group == self.GROUPS[8], "Unexpected product lookup")
        return {str(i): root / f"sample-{i}" for i in range(38)}

    def snapshot(self, array):
        require(array == "399", "Unexpected prior array")
        return "", "\n".join(f"399_{i}|{900+i}|CANCELLED|0:0|fixture|peer|0|o2-rebuild|grit_nodes"
                             for i in sorted(rec.GROUPS))


@contextmanager
def review(home):
    fixture = Synthetic(home)
    with patch.object(rec, "catalogue", return_value=fixture):
        yield rec.Review(fixture, fixture, "fixture", ["peer"])


def prepare(home):
    state = home / adm.STATE
    for name in LOCKS:
        path = state / name
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        adm.create(path, b"")
    fixture = Synthetic(home)
    fixture.p.SB5.mkdir(mode=0o700)
    targets = fixture.targets(fixture.p.SB5, fixture.GROUPS[8])
    stamps, outputs = {}, {}
    for key, target in targets.items():
        outputs[key] = adm.create(target, ("fixture-" + key).encode())
        info = target.stat()
        stamps[key] = [[info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns], outputs[key]]
    report = dict(group=fixture.GROUPS[8], code=fixture.WORKER, job="2008", outputs=outputs)
    saved = dict(report=report, targets={k: str(p) for k, p in targets.items()}, published=stamps)
    reference = adm.create(state / "group-008/published.json", envelope(saved))
    plan = dict(groups=sorted(rec.GROUPS), slots=1, capacity_reviewed=False, prior={}, recheck=[],
                token=secrets.token_hex(16), worker=fixture.WORKER, kit=fixture.INVENTORY, reference=reference)
    previous = dict(plan=plan, array="399", active={}, verified=True, finished={}, halted=None)
    adm.create(state / "remaining/current.json", envelope(previous))
    with review(home) as assessment:
        closure = assessment.inspect()
    decision = dict(operator="synthetic-only", action="approve-one-07-restart",
                    closure_sha256=rec.digest(closure))
    return adm.create(home / "synthetic-approval", adm.encode(decision), 0o400)


def reserve(home, pin):
    with review(home) as assessment:
        return adm.reserve(restart=assessment, approval=home / "synthetic-approval", approval_sha256=pin)


def require_exclusion(home):
    paths = [home / adm.STATE / name for name in LOCKS] + [adm.registry() / "owner.lock"]
    for path in paths:
        try:
            with rec.locked_file(path):
                raise AssertionError("Simultaneous lock ownership " + str(path))
        except BlockingIOError:
            continue


def compete(run, role, other, home, pin):
    if role == "B":
        with review(home) as assessment:
            closure = assessment.inspect()
        require(rec.digest(closure) == json.loads(adm.read(home / "synthetic-approval", pin))["closure_sha256"],
                "Peer closure mismatch")
        with rejected("Content mismatch"):
            reserve(home, "0" * 64)

    # Force real overlap even when the peers run at very different speeds.
    # The winner cannot install a reservation until its rival has been denied.
    begin = adm.begin

    def after_contention(*args, **kwargs):
        run.wait("excluded-" + other)
        return begin(*args, **kwargs)

    run.signal("ready-" + role)
    run.wait("ready-" + other)
    try:
        with patch.object(adm, "begin", after_contention):
            work = reserve(home, pin)
        result = [work.name, adm.Journal(work).head]
    except BlockingIOError:
        run.signal("excluded-" + role)
        result = None
    run.signal("outcome-" + role, result)
    peer = run.wait("outcome-" + other)
    require((result is None) != (peer is None), "Expected exactly one winner")
    name, head = result or peer
    journal = adm.Journal(adm.registry() / name)
    journal.expect("reserved")
    saved = rec.link(journal)
    require(journal.head == head and adm.read(adm.registry() / "active.json") == adm.encode(name)
            and rec.digest(saved) == json.loads(adm.read(home / "synthetic-approval", pin))["closure_sha256"]
            and {p.name for p in adm.registry().iterdir()} ==
            {name, "owner.lock", "active.json", rec.link_path(saved["plan"]).name},
            "Inconsistent reservation or restart proof")
    if peer:
        with rejected("Previous owner does not match controller"):
            reserve(home, pin)
    return name


# ==============================================================================
#  3. Stop at the durable consumption boundary and after a guarded return
# ==============================================================================

def interrupted(run, pin):
    def stop_before_begin(root, name, *, restart):
        require(root == adm.registry(), "Wrong reservation root")
        run.signal("consumed", [name, restart["sha256"]])
        run.wait("blocked-B")
        os._exit(STOPPED)

    with run.home("interrupted") as home, patch.object(adm, "begin", stop_before_begin):
        reserve(home, pin)
    raise AssertionError("Interruption point missed")


def confirm_interruption(home, pin, consumed):
    successor, checksum = consumed
    with rec.locked_history(home / adm.STATE):
        previous = adm.receipt(home / adm.STATE / "remaining/current.json")
        path = rec.link_path(rec.digest(previous["plan"]))
        raw = adm.read(path, checksum)
        record = json.loads(raw, object_pairs_hook=adm.unique)
        rec.approval_record(adm.read(home / "synthetic-approval", pin), record["closure"])
        require(record["successor"] == successor and record["closure"]["plan"] == rec.digest(previous["plan"])
                and rec.digest(record["approval"]) == pin
                and {p.name for p in adm.registry().iterdir()} == {"owner.lock", path.name},
                "Expected consumption without a successor")
    with rejected("interrupted reservation"):
        reserve(home, pin)
    adm.read(path, checksum)


class Markers:
    """Only fixed observations and exclusive marker files. No external calls."""

    def __init__(self, home):
        self.home = home
        self.confirmed = False

    def release(self, array, index):
        require(array == "501" and index in ("152", "2"), "Unexpected marker")
        adm.create(self.home / ("marker-" + index), adm.encode([array, index]))

    def snapshot(self, array):
        require(array == "501", "Unexpected array")
        held = [f"501|{i}|PENDING|JobHeldUser||o2-rebuild|grit_nodes" for i in (2, 9, 152)
                if not (self.home / f"marker-{i}").exists()]
        row = "501_152|752|COMPLETED|0:0|fixture|peer|0|o2-rebuild|grit_nodes"
        return "\n".join(held), row if self.confirmed else ""


def monitor(run):
    # Seed only the synthetic evidence consumed at the monitor boundary.
    # The pinned guard and launcher have separate offline integration tests.
    with run.home("monitor") as home:
        work = adm.reserve()
        state = home / adm.STATE
        for folder in ("remaining", "group-008", "group-152"):
            (state / folder).mkdir(mode=0o700, parents=True)
        ref = adm.create(state / "group-008/published.json", envelope({"synthetic": 8}))
        plan = dict(groups=[2, 9, 152], prior={}, reference=ref, slots=1)
        current = dict(array="501", plan=plan, active={}, halted=None, verified=True, finished={})
        path = state / "remaining/current.json"
        adm.create(path, envelope(current))
        requested = dict(array="2,9,152%1", submit_sha256=adm.LAUNCHERS["submit_slurm.py"],
                         receipt_sha256=ref, settings_sha256=ref, evidence_sha256=ref)
        guard = work / "oxygen_task_guard.py"
        files = {guard.name: adm.create(guard, b"# synthetic marker only\n")}
        with adm.decision(work) as journal:
            journal.save("armed", array="501", groups=plan["groups"], plan_hash=rec.digest(plan),
                         partition="grit_nodes", cluster="fixture", eligible=["peer"], files=files,
                         requested=requested, kit=str(home), lock=ref)
        require(adm.tick(work, Markers(home), 152) == "released", "Missing initial marker")
        output = work / "slurm-752-synthetic"
        output.mkdir(mode=0o700)
        common = dict(launcher_interface=3, startup_id=output.name, array_job="501", array_task="152",
                      job="752", job_name=adm.JOB, partition="grit_nodes", host="peer",
                      batch_sha256=adm.LAUNCHERS["run_slurm.py"], allocated_node="peer")
        startup = dict(common, schema=1, event="startup", attempt_id=work.name, requested=requested,
                       cluster="fixture", array_task_count="3", node_count="1", restart_count="0",
                       cpus_per_task="2", mem_per_node="524288")
        pin = adm.create(output / "startup.json", adm.encode(startup))
        ready = dict(common, **requested, status="passed", startup_sha256=pin, startup_attempt=work.name,
                     worker_sha256=files[guard.name], submit_dir=str(home), cwd=str(work), lock_sha256=ref,
                     environments={"ocean-core": {"restricted_child": {"numpy_check": "passed"}}})
        adm.create(output / "preflight.json", adm.encode(ready))
        published = adm.create(state / "group-152/published.json", envelope({"synthetic": 152}))
        current["finished"]["152"] = published
        adm.replace_record(path, dict(record=current, sha256=rec.digest(current)))
        with adm.decision(work) as journal:
            entry = adm.verify_starts(journal, output)
            journal.save("returned", entry=dict(entry, receipt=published), claim_job="752")
            run.signal("return-tip", [work.name, journal.head])
            os._exit(STOPPED)


def resume(run):
    name, head = run.wait("return-tip")
    with run.home("monitor") as home:
        work = adm.registry() / name
        journal = adm.Journal(work)
        journal.expect("returned")
        require(journal.head == head, "Lost monitor decision")
        markers = Markers(home)
        require(adm.tick(work, markers) == "unresolved" and not (home / "marker-2").exists(),
                "Advanced without accounting")
        markers.confirmed = True
        require(adm.tick(work, markers) == "reconciled" and adm.tick(work, markers) == "released"
                and adm.tick(work, markers) == "unresolved", "Incorrect monitor continuation")
        state = adm.Journal(work).state
        require(state["current"] == "2" and set(state["done"]) == {"152"}
                and {p.name for p in home.glob("marker-*")} == {"marker-152", "marker-2"},
                "Duplicate or renumbered marker")
        for index in ("152", "2"):
            adm.read(home / ("marker-" + index), rec.digest(["501", index]))


def expect_stop(target, *args):
    child = SPAWN.Process(target=target, args=args)
    child.start()
    child.join(20)
    if child.is_alive():
        child.kill()
        child.join()
        raise TimeoutError("Diagnostic child failed to stop")
    require(child.exitcode == STOPPED, "Unexpected diagnostic child exit")


# ==============================================================================
#  4. Exchange one-shot signals between independent peers
# ==============================================================================

def visibility(run, role):
    old, new = b"A" * 8192, b"B" * 8192
    if role == "A":
        for root in run.roots:
            adm.create(root / "payload", old)
        run.signal("initial")
        before = run.wait("rewritten")
        require(len(before) == len(run.roots), "Incomplete rewrite report")
        for root, stamp in zip(run.roots, before):
            path = root / "payload"
            require(path.stat().st_mtime_ns == stamp, "Modification time changed")
            with rejected("Content mismatch"):
                adm.read(path, adm.sha(old), product=True)
            adm.read(path, adm.sha(new), product=True)
    else:
        run.wait("initial")
        before = []
        for root in run.roots:
            path = root / "payload"
            adm.read(path, adm.sha(old), product=True)
            info = path.stat()
            before.append(info.st_mtime_ns)
            with path.open("r+b") as stream:
                stream.write(new)
                stream.flush()
                os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
                os.fsync(stream.fileno())
            adm.sync(root)
        run.signal("rewritten", before)


def peer(run, role):
    require(role in ("A", "B"), "Unknown peer")
    os.umask(0o077)
    run.validate()
    other = "B" if role == "A" else "A"
    try:
        visibility(run, role)
        if role == "A":
            pins = {}
            for case in ("race", "interrupted", "monitor"):
                (run.roots[0] / case).mkdir(mode=0o700)
                if case != "monitor":
                    with run.home(case) as home:
                        pins[case] = prepare(home)
            adm.sync(run.roots[0])
            with run.home("race") as home, rec.locked_history(home / adm.STATE):
                run.signal("held-A")
                run.wait("blocked-A")
            run.signal("released-A", pins)
        else:
            run.wait("held-A")
            with run.home("race") as home:
                require_exclusion(home)
            run.signal("blocked-A")
            pins = run.wait("released-A")

        with run.home("race") as home:
            winner = compete(run, role, other, home, pins["race"])
        run.signal("winner-" + role, winner)
        require(run.wait("winner-" + other) == winner, "Peer reservations disagree")

        if role == "B":
            expect_stop(interrupted, run, pins["interrupted"])
            run.signal("exited-B")
            run.wait("exited-A")
            resume(run)
        else:
            consumed = run.wait("consumed")
            with run.home("interrupted") as home:
                require_exclusion(home)
                run.signal("blocked-B")
                run.wait("exited-B")
                confirm_interruption(home, pins["interrupted"], consumed)
            expect_stop(monitor, run)
            run.signal("exited-A")

        run.signal("finished-" + role, dict(host=os.uname().nodename, pid=os.getpid(), winner=winner))
    except BaseException:
        if not os.path.lexists(run.roots[0] / "abort.json"):
            run.signal("abort", role)
        raise


# ==============================================================================
#  5. Rehearse locally with no remote transport or user-supplied paths
# ==============================================================================

@contextmanager
def disposable():
    nonce = secrets.token_hex(16)
    previous = os.umask(0o077)
    try:
        with tempfile.TemporaryDirectory(prefix="oxygen-rehearsal-", dir="/tmp") as directory:
            base = Path(directory).resolve(strict=True)
            roots = tuple(base / f"probe-{nonce}-{store}" for store in STORES)
            for root, store in zip(roots, STORES):
                root.mkdir(mode=0o700)
                adm.create(root / "fixture", adm.encode([nonce, store]), 0o400)
            yield Run(nonce, roots)
        require(not os.path.lexists(base), "Temporary fixture remains")
    finally:
        os.umask(previous)


def rehearse():
    offline_only([])
    with disposable() as run:
        peers = []
        try:
            for role in ("A", "B"):
                process = SPAWN.Process(target=peer, args=(run, role))
                process.start()
                peers.append(process)
            deadline = time.monotonic() + 50
            for process in peers:
                process.join(max(0, deadline - time.monotonic()))
            require(all(p.exitcode == 0 for p in peers), "Incomplete peer rehearsal")
            reports = [run.wait("finished-" + role, timeout=0) for role in ("A", "B")]
            require([r["pid"] for r in reports] == [p.pid for p in peers]
                    and reports[0]["winner"] == reports[1]["winner"]
                    and all(r["host"] == os.uname().nodename for r in reports), "Invalid local peer evidence")
        finally:
            for process in peers:
                if process.is_alive():
                    process.kill()
                process.join()
    return dict(scope="local processes only", hosts=1, peers=2, locks_per_direction=len(LOCKS) + 1,
                equal_size_rewrites=len(STORES), reservations=1, interrupted_replays=0,
                completed=[152], outstanding=[2], withheld=[9], cleanup="verified")


if __name__ == "__main__":
    offline_only(sys.argv[1:])
    print(json.dumps(rehearse(), sort_keys=True))
