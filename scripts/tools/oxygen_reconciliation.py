# ==============================================================================
#  Reconcile an earlier controller 07 array before a single fresh reservation
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Site validation and human review are pending.
#
#  Library for oxygen_supervised.py. Inputs are the pinned kit, controller and
#  admission history, independent observations and an external approval.
#  Offline usage is in scripts/tools/test_oxygen_reconciliation.py.
# ==============================================================================

"""No scheduler mutations, recovery actions or operator approval generation."""

from contextlib import contextmanager, ExitStack
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
from types import ModuleType
from unittest.mock import patch

import oxygen_admission as adm
from oxygen_admission import encode, read, receipt, require, sha


# ==============================================================================
#  1. Use the controller lock order and the pinned publication layout
# ==============================================================================

REFERENCE = "9a7f8d093eaf885b082ade3ba32d5d6ab152feb0045a17671053f9b9151a94b0"
GROUPS = set(range(153)) - {8}
FAILURES = {"FAILED", "TIMEOUT", "OUT_OF_MEMORY", "NODE_FAIL", "CANCELLED"}
PIN = re.compile("[a-f0-9]{64}")
ID = re.compile("[1-9][0-9]*")


def digest(value):
    return sha(encode(value))


def catalogue(base):
    """Load only the inventory-checked path constructors, as in the offline audit."""
    kit = Path.home() / base.KIT
    files = base.check_kit(kit)
    dependencies = {name: ModuleType(name) for name in ("netCDF4", "numpy")}
    for name in ("phase5_checkpoint", "phase5", "rebuild_products"):
        path = kit / (name + ".py")
        module = ModuleType(name)
        module.__file__ = str(path)
        raw = base.checked(path, files[path.name])
        with patch.dict(sys.modules, dependencies):
            exec(compile(raw, str(path), "exec"), vars(module))
        dependencies[name] = module
    return dependencies["rebuild_products"]


@contextmanager
def locked_file(path):
    """Open an existing lock only. Never initialize scientific state."""
    adm.private(path.parent)
    read(path)
    with path.open("r+b") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = os.fstat(stream.fileno())
        require(os.path.samestat(info, path.lstat()), "Replaced controller lock")
        yield


@contextmanager
def locked_history(state, *, controller_owns_locks=False):
    remaining = state / "remaining"
    adm.private(state)
    adm.private(remaining)
    with ExitStack() as stack:
        if not controller_owns_locks:
            stack.enter_context(locked_file(state / "submission/pilot.lock"))
            stack.enter_context(locked_file(remaining / "gate.lock"))
            stack.enter_context(adm.ownership())
        for folder in [state, *sorted(state.glob("slot-*")), *sorted(state.glob("group-*")),
                       *sorted(remaining.glob("task-*"))]:
            adm.private(folder)
            if folder.parent == remaining:
                require(folder.name in {f"task-{i}" for i in GROUPS}
                        and {p.name for p in folder.iterdir()} == {"pilot.lock"}, "Unknown task state")
            if folder.name.startswith("group-"):
                require(folder.name in {f"group-{i:03d}" for i in range(153)}, "Unknown group state")
            lock = folder / "pilot.lock"
            if os.path.lexists(lock):
                stack.enter_context(locked_file(lock))
        yield


def publications(state, base, expected, jobs):
    products = catalogue(base)
    labels = {str(i): list(group) for i, group in enumerate(products.GROUPS)}
    for i in range(153):
        key = str(i)
        folder = state / f"group-{i:03d}"
        if not os.path.lexists(folder):
            require(key not in expected, "Missing publication")
            continue
        names = {p.name for p in folder.iterdir()}
        require(not names.intersection({"workspace.json", "publishing.json"}),
                "Recover retained work separately")
        if key not in expected:
            require(not names - {"pilot.lock"}, "Unresolved group or unexplained publication")
            continue
        saved = receipt(folder / "published.json", expected[key])
        paths = products.targets(products.p.SB5, products.GROUPS[i])
        require(saved["targets"] == {name: str(path) for name, path in paths.items()},
                "Unexpected publication paths")
        report = saved["report"]
        worker = report["code"]
        job = report["job"]
        require((worker == base.WORKER or (i == 8 and worker == REFERENCE))
                and ID.fullmatch(job) and jobs.get(key, job) == job, "Wrong published worker or job")
        adm.verify_products(dict(worker=worker, labels=labels), dict(finished=expected), key, job)


# ==============================================================================
#  2. Require exact terminal evidence for every original array element
# ==============================================================================

def check_controller(current, base):
    plan = current["plan"]
    groups = plan["groups"]
    prior = plan["prior"]
    recheck = plan["recheck"]
    slots = plan["slots"]
    require(set(current) == {"array", "plan", "active", "verified", "finished", "halted"}
            and isinstance(current["array"], str) and ID.fullmatch(current["array"])
            and current["active"] == {} and current["halted"] is None
            and type(current["verified"]) is bool and (current["verified"] or not current["finished"]),
            "Unknown, active or unresolved controller")
    require(set(plan) == {"token", "kit", "worker", "groups", "slots", "capacity_reviewed",
                          "recheck", "reference", "prior"}
            and plan["kit"] == base.INVENTORY and plan["worker"] == base.WORKER
            and re.fullmatch("[0-9a-f]{32}", plan["token"])
            and type(slots) is int and slots in range(1, 5) and plan["capacity_reviewed"] is (slots > 2)
            and groups and all(type(i) is int for i in groups + recheck)
            and groups == sorted(set(groups)) and set(groups) <= GROUPS
            and set(prior) == set(map(str, GROUPS - set(groups)))
            and recheck == sorted(set(recheck)) and set(map(str, recheck)) <= prior.keys()
            and current["finished"].keys() <= set(map(str, groups))
            and all(PIN.fullmatch(v) for v in [plan["reference"], *prior.values(),
                                               *current["finished"].values()]), "Invalid prior plan")


def terminal(current, scheduler, cluster, eligible):
    array = current["array"]
    queue, accounting = scheduler.snapshot(array)
    require(queue == "", "Still queued or potentially executable")
    outcomes = {}
    jobs = set()
    for line in accounting.splitlines():
        task, job, status, code, site, node, restarts, name, partition = line.split("|")
        parent, _, key = task.partition("_")
        success = status == "COMPLETED"
        require(parent == array and key not in outcomes and ID.fullmatch(job) and job not in jobs
                and site == cluster and partition == "grit_nodes" and name == adm.JOB and restarts == "0"
                and (node in eligible or (status == "CANCELLED" and node in ("", "None assigned")))
                and re.fullmatch("[0-9]+:[0-9]+", code)
                and ((success and code == adm.EXIT_OK) or status in FAILURES)
                and success == (key in current["finished"]), "Conflicting terminal evidence")
        outcomes[key] = dict(job=job, node=node, status=status, code=code)
        jobs.add(job)
    require(outcomes.keys() == set(map(str, current["plan"]["groups"])), "Incomplete terminal history")
    return outcomes


def check_supervision(journal, current, outcomes, cluster, eligible):
    state = journal.state
    journal.expect("submitted", "armed", "release_intent", "released", "admitted", "claimed",
                   "returned", "reconciled", "halted")
    require(state["array"] == current["array"] and state["groups"] == current["plan"]["groups"]
            and state["cluster"] == cluster and state["partition"] == "grit_nodes"
            and state["eligible"] == eligible and state["worker"] == current["plan"]["worker"]
            and state["inventory"] == current["plan"]["kit"], "Mismatched supervision")
    adm.check_files(journal)
    active = state["current"]
    entry = state.get("entry")
    returned = entry and "receipt" in entry
    adm.check_receipts(state, current, active if returned else None)
    for key, done in state["done"].items():
        row = outcomes[key]
        require((row["job"], row["node"]) == (done["job"], done["node"]), "Changed prior success")
    for key, row in outcomes.items():
        if key not in state["done"] and key != active:
            require(row["status"] == "CANCELLED", "Unissued task executed")
    output = None
    if entry:
        row = outcomes[active]
        require((row["job"], row["node"]) == (entry["job"], entry["node"]),
                "Conflicting interrupted task")
        if returned:
            require(entry["receipt"] == current["finished"][active] and state["claim_job"] == row["job"],
                    "Conflicting guarded return")
        output = journal.work / entry["startup_id"]
    observed = adm.verify_starts(journal, output)
    if returned:
        observed["receipt"] = current["finished"][active]
    require(observed == entry, "Changed startup evidence")
    check_samples(journal, outcomes)


def check_samples(journal, outcomes):
    """A later snapshot cannot erase contradictory rows recorded earlier."""
    state = journal.state
    released = set()
    terminal_seen = set()
    for path in sorted(journal.events.iterdir()):
        changes = receipt(path)["changes"]
        if changes["phase"] == "release_intent" and "current" in changes:
            released.add(changes["current"])
        sample = changes.get("sample")
        if not sample:
            continue
        queued = set()
        for line in sample["queue"].splitlines():
            parent, key, status, reason, node, name, partition = line.split("|")
            require(parent == state["array"] and key in outcomes and key not in queued
                    and key not in terminal_seen and name == adm.JOB and partition == state["partition"]
                    and (key in released or (status, reason) == ("PENDING", "JobHeldUser"))
                    and (status == "PENDING" or (status in ("RUNNING", "CONFIGURING", "COMPLETING")
                                                 and node == outcomes[key]["node"])),
                    "Contradictory recorded queue")
            queued.add(key)

        seen = set()
        for line in sample["accounting"].splitlines():
            task, job, status, code, site, node, restarts, name, partition = line.split("|")
            parent, _, key = task.partition("_")
            require(parent == state["array"] and key in outcomes and key not in seen
                    and site == state["cluster"] and restarts == "0" and name == adm.JOB
                    and partition == state["partition"], "Contradictory recorded accounting")
            seen.add(key)
            row = outcomes[key]
            if status != "PENDING":
                require((job, node) == (row["job"], row["node"]), "Changed allocation")
            if status in ("PENDING", "CONFIGURING", "RUNNING", "COMPLETING"):
                require(key not in terminal_seen and code == adm.EXIT_OK
                        and (key in released or status == "PENDING"), "Conflicting execution history")
            else:
                require(key not in queued and (status, code) == (row["status"], row["code"]),
                        "Changed terminal outcome")
                terminal_seen.add(key)


# ==============================================================================
#  3. Bind one operator decision to an independently reproducible closure
# ==============================================================================

def approval_record(raw, closure):
    value = json.loads(raw, object_pairs_hook=adm.unique)
    operator = value["operator"]
    require(isinstance(operator, str) and operator.strip() and raw == encode(dict(
        operator=operator, action="approve-one-07-restart", closure_sha256=digest(closure))),
        "Expected explicit approval for this exact closure")
    return value


def link_path(plan_hash):
    require(PIN.fullmatch(plan_hash), "Invalid restart identity")
    return adm.registry() / f"restart-{plan_hash}.json"


def link(journal):
    ref = journal.state["restart"]
    path = link_path(ref["plan"])
    raw = read(path, ref["sha256"])
    saved = json.loads(raw, object_pairs_hook=adm.unique)
    require(stat.S_IMODE(path.lstat().st_mode) == 0o400 and saved["successor"] == journal.work.name
            and saved["closure"]["plan"] == ref["plan"], "Broken restart link")
    approval_record(encode(saved["approval"]), saved["closure"])
    return saved["closure"]


def chain(owner, journals, records, history):
    """Account for every attempt, including crashes during approval consumption."""
    unseen = set(journals)
    while owner is not None:
        require(owner in unseen, "Missing or cyclic supervisor history")
        unseen.remove(owner)
        journal = journals[owner]
        if "restart" not in journal.state:
            break
        previous = link(journal)
        records.remove(link_path(previous["plan"]))
        require(all(history.get(k) == v for k, v in previous["history"].items()),
                "Previously closed history changed")
        owner = previous["owner"]
    require(not unseen and not records, "Orphaned attempt or interrupted reservation")


class Review:
    def __init__(self, base, scheduler, cluster, eligible):
        self.base = base
        self.scheduler = scheduler
        self.cluster = cluster
        self.eligible = eligible
        self.state = Path.home() / adm.STATE

    def inspect(self):
        """Produce evidence for review. No approval, closure or reservation."""
        with locked_history(self.state):
            return self._evaluate()

    def _evaluate(self, successor=None):
        root = adm.registry()
        owner_path = root / "active.json"
        owner = None
        if os.path.lexists(owner_path):
            owner = json.loads(read(owner_path))
            require(isinstance(owner, str) and re.fullmatch("[0-9a-f]{32}", owner),
                    "Invalid admission owner")
        journals = {}
        records = set()
        for path in root.iterdir():
            if path.name in ("active.json", "owner.lock"):
                continue
            if path.name.startswith("restart-"):
                records.add(path)
            else:
                journals[path.name] = adm.Journal(path)
        remaining = self.state / "remaining"
        path = remaining / "current.json"
        if successor:
            require(owner == successor.work.name, "Wrong successor")
            journals.pop(owner)
            saved = link(successor)
            records.remove(link_path(saved["plan"]))
            path = remaining / (saved["plan"] + ".json")
            owner = saved["owner"]
        current = receipt(path)
        check_controller(current, self.base)
        plan = current["plan"]
        pin = digest(plan)
        require((not journals and owner is None) or
                (owner in journals and journals[owner].state.get("plan_hash") == pin),
                "Previous owner does not match controller")
        supervised = {}
        for journal in journals.values():
            key = journal.state.get("plan_hash")
            require(key and key not in supervised and journal.state.get("array"),
                    "Ambiguous or unassigned submission")
            supervised[key] = journal

        expected = {**plan["prior"], **current["finished"], "8": plan["reference"]}
        history, jobs = {}, {}
        arrays, tokens = set(), set()
        transitions = []
        for item in sorted(remaining.iterdir()):
            if item.name == "gate.lock" or item.name.startswith("task-"):
                continue
            if successor and item.name == "current.json":
                continue
            prior = receipt(item)
            check_controller(prior, self.base)
            old = prior["plan"]
            key = digest(old)
            known = expected if item == path else plan["prior"]
            require((item.name == "current.json" or item.name == key + ".json")
                    and key not in history and prior["array"] not in arrays and old["token"] not in tokens
                    and old["reference"] == plan["reference"]
                    and set(plan["groups"]) <= set(old["groups"])
                    and {**old["prior"], **prior["finished"]}.items() <= known.items(),
                    "Conflicting controller history")
            arrays.add(prior["array"])
            tokens.add(old["token"])
            transitions.append((set(old["prior"]), set(old["prior"]) | set(prior["finished"])))
            outcomes = terminal(prior, self.scheduler, self.cluster, self.eligible)
            journal = supervised.pop(key, None)
            if journal:
                check_supervision(journal, prior, outcomes, self.cluster, self.eligible)
            for i in prior["finished"]:
                require(i not in jobs, "Repeated successful execution")
                jobs[i] = outcomes[i]["job"]
            history[key] = dict(array=prior["array"], controller=sha(read(item)), outcomes=outcomes,
                                attempt=journal.work.name if journal else None,
                                head=journal.head if journal else None)
        # Publication history may grow between arrays, never fork or regress.
        transitions.sort(key=lambda pair: (len(pair[0]), len(pair[1])))
        for earlier, later in zip(transitions, transitions[1:]):
            require(earlier[1] <= later[0], "Conflicting publication histories")
        require(not supervised and pin in history and receipt(path) == current, "Incomplete history")
        chain(owner, journals, records, history)
        pending = sorted(GROUPS - set(map(int, expected)))
        require(pending, "Nothing remains to restart")
        publications(self.state, self.base, expected, jobs)
        next_plan = dict(prior={**plan["prior"], **current["finished"]}, groups=pending,
                         slots=1, capacity_reviewed=False, reference=plan["reference"],
                         kit=plan["kit"], worker=plan["worker"],
                         recheck=[] if current["verified"] else plan["recheck"])
        return dict(schema=1, owner=owner, plan=pin, history=history, tokens=sorted(tokens),
                    cluster=self.cluster, eligible=self.eligible, next_plan=next_plan)

    def reserve(self, approval, approval_sha256):
        require(isinstance(approval, Path) and isinstance(approval_sha256, str)
                and PIN.fullmatch(approval_sha256), "Missing pinned operator approval")
        with locked_history(self.state):
            closure = self._evaluate()
            require(stat.S_IMODE(approval.lstat().st_mode) == 0o400, "Expected sealed operator approval")
            decision = approval_record(read(approval, approval_sha256), closure)
            name = secrets.token_hex(16)
            record = dict(closure=closure, approval=decision, successor=name)
            # Consume first. Failure anywhere after exclusive creation leaves
            # a blocking record even if the new directory never appears.
            pin = adm.create(link_path(closure["plan"]), encode(record), 0o400)
            return adm.begin(adm.registry(), name, restart=dict(plan=closure["plan"], sha256=pin))

    def verify_handoff(self, journal, plan):
        """Called from the shim while 07 holds submission and gate, under ownership."""
        with locked_history(self.state, controller_owns_locks=True):
            closure = link(journal)
            require(self._evaluate(journal) == closure, "Restart evidence changed after reservation")
            require(plan["token"] not in closure["tokens"]
                    and encode(plan) == encode(dict(closure["next_plan"], token=plan["token"])),
                    "Wrong restart plan or reused token")
