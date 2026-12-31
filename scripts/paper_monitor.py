# ==============================================================================
#  Recover a disposable paper simulation from verified local records
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Synthetic evidence only.
#
#  Imported by scripts/ocean_pipeline.py for replay. No work on import.
#  Reads the plan and local pins. Writes private mock records under /tmp.
#  See docs/ocean_pipeline.md for the rehearsal and its interruption points.
# ==============================================================================

"""One local fixture per attempt. No scheduler transport or scientific worker."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re


PHASES = ("intent", "released", "returned", "accounted", "verified")
TEMP = Path("/tmp").resolve()
PREFIX = "cesm-paper-replay-"


def completed_row(index, start):
    return (f'700_{index}|{start["job"]}|COMPLETED|0:0|fixture|'
            f'{start["node"]}|0|paper-simulation|fixture')


# ==============================================================================
#  1. Keep exclusive records and a separate high-water mark for each attempt
# ==============================================================================

class Fixture:
    """Use only the pinned byte, file and directory helpers in the private copy."""

    def __init__(self, simulation, root, token):
        self.io = simulation.local.observer
        self.io.require(re.fullmatch("[0-9a-f]{32}", token), "Invalid synthetic attempt")
        self.root = root / (PREFIX + token)
        self.identity = dict(version=1, plan=simulation.pin, attempt=token,
                             groups=simulation.state["groups"], array=simulation.state["array"])
        self.sim = simulation
        self.sim.attempt = token

    def initialize(self):
        self.root.mkdir(mode=0o700)
        self.io.sync(self.root.parent)
        self.io.create(self.root / "identity", self.io.encode(self.identity), 0o400)
        self.io.create(self.root / "head", self.io.encode([]))

    @contextmanager
    def locked(self, *, wait=False):
        self.io.private(self.root)
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            flags = fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB
            fcntl.flock(fd, flags)
            self.io.require(os.path.samestat(os.fstat(fd), self.root.lstat()), "Changed fixture")
            self.io.read(self.root / "identity", self.io.sha(self.io.encode(self.identity)))
            self.io.require(not (self.root / "stopped").exists(), "Stopped simulation")
            try:
                self.restore()
                yield
            except (ValueError, OSError, KeyError, TypeError) as error:
                # Do not let a later clean observation erase a witnessed conflict.
                self.io.create(self.root / "stopped", b"conflict", 0o400)
                if isinstance(error, (KeyError, TypeError)):
                    raise ValueError("Malformed synthetic checkpoint") from error
                raise
        finally:
            os.close(fd)

    def append(self, phase, index, data):
        name = f"{index}.{phase}"
        raw = self.io.encode(dict(identity=self.identity, name=name, data=data))
        digest = self.io.create(self.root / name, raw, 0o400)
        self.head.append([name, digest])
        self.io.replace_record(self.root / "head", self.head)

    def restore(self):
        """Rebuild a strict prefix. A torn append, missing suffix or extra file stops replay."""
        sim = self.sim
        self.io.require(not sim.trace and not sim.stopped, "Expected a fresh monitor")
        paths = {p.name for p in self.root.iterdir()}
        names = [f"{i}.{phase}" for i in self.identity["groups"] for phase in PHASES]
        self.head = []
        self.phase = None
        self.intent = None
        self.rows = []
        for name in names:
            if name not in paths:
                break
            index, phase = name.split(".")
            raw = self.io.read(self.root / name)
            event = json.loads(raw, object_pairs_hook=self.io.unique)
            self.io.require(isinstance(event, dict) and "data" in event, "Invalid event")
            data = event["data"]
            expected = dict(identity=self.identity, name=name, data=data)
            self.io.require(raw == self.io.encode(expected), "Conflicting fixture identity")
            self.head.append([name, self.io.sha(raw)])
            self.phase = phase
            if phase == "returned":
                self.io.require(isinstance(data, dict) and set(data) == {"checkpoint", "output"}
                                and isinstance(data["output"], str), "Invalid return")
                sim.checkpoints[index] = data["checkpoint"]
                sim.outputs[index] = data["output"].encode()
                sim.verify(index)
            elif phase == "accounted":
                self.io.require(data == completed_row(index, sim.checkpoints[index]["start"]),
                                "Conflicting scheduler record")
                self.rows.append(data)
            else:
                start = sim.record(index)[0]["start"]
                self.io.require(data == start, "Conflicting allocation")
                if phase == "intent":
                    self.intent = index
                elif phase == "released":
                    self.intent = None
                    sim.trace.append(index)
                    sim.state["current"] = index
                elif phase == "verified":
                    sim.state["done"][index] = dict(job=start["job"], node=start["node"])
                    sim.state["current"] = None
        expected_paths = {"identity", "head"} | {name for name, _ in self.head}
        self.io.require(paths == expected_paths, "Unexpected file or interrupted record")
        self.io.read(self.root / "head", self.io.sha(self.io.encode(self.head)))


# ==============================================================================
#  2. Compare durable execution evidence with the synthetic scheduler
# ==============================================================================

    def snapshot(self):
        # The mock scheduler retains each hold until its own release record.
        # Only its accounting records supply terminal rows, never a return.
        held = [f"700|{i}|PENDING|JobHeldUser||paper-simulation|fixture"
                for i in self.identity["groups"] if i not in self.sim.trace]
        return "\n".join(held), "\n".join(self.rows)

    def poll(self, pause=None):
        sim = self.sim
        with self.locked():
            if self.phase == "intent":
                return "withheld"
            current = sim.state["current"]
            result = sim.advance(*self.snapshot(), separate_confirmation=True)
            if result == "verified":
                self.io.require(self.phase == "accounted", "Missing durable accounting")
                self.append("verified", current, sim.checkpoints[current]["start"])
                return "verified"
            if result != "simulated release":
                return result
            index = sim.state["current"]
            start = sim.record(index)[0]["start"]
            self.append("intent", index, start)
            if pause == "intent":
                return "intent"
            self.append("released", index, start)
            return "released"

    def supply(self, index, phase):
        """Fixture driver only. A restored monitor never calls this to fill a gap."""
        # Only the original driver can supply the return and accounting.
        # Wait for the observer to leave, then reload and validate the entire
        # attempt under the lock before appending either one-time record.
        with self.locked(wait=True):
            self.io.require(self.sim.state["current"] == index, "Unexpected synthetic task")
            if phase == "returned" and self.phase == "released":
                record, output = self.sim.record(index)
                self.append(phase, index, dict(checkpoint=record, output=output.decode()))
            elif phase == "accounted" and self.phase == "returned":
                start = self.sim.checkpoints[index]["start"]
                self.append(phase, index, completed_row(index, start))
            else:
                raise ValueError("Unsolicited or duplicate synthetic event")


# ==============================================================================
#  3. Reserve one durable attempt before the first release
# ==============================================================================

def locate(initial, resume):
    """Resolve by selection even when the process died before returning its token."""
    io = initial.local.observer
    plan = initial.plan
    # Exclude mutable source pins and period order from the lookup key. Changes
    # to either must fail the full identity check, never open another attempt.
    periods = plan.get("period_groups", plan["groups"])
    selection = [plan["product"]["variable"], plan["model"], plan["scenario"],
                 plan["window"], plan["resolution"], sorted(periods.values())]
    if "tasks" in plan:
        selection.insert(0, "workflow")
    key = io.sha(io.encode(selection))
    root = TEMP / f"cesm-paper-selection-{os.getuid()}-{key}"
    reservation = root / "attempt"

    if resume is None:
        try:
            root.mkdir(mode=0o700)
        except FileExistsError:
            pass
        else:
            # Exclusive creation wins once. An interrupted initialization leaves
            # an incomplete slot that cannot be mistaken for a new selection.
            io.sync(TEMP)
            io.create(reservation, initial.attempt.encode(), 0o400)
            Fixture(initial, root, initial.attempt).initialize()
    else:
        io.require(re.fullmatch("[0-9a-f]{32}", resume), "Invalid synthetic attempt")
        if not os.path.lexists(root):
            # Earlier explicitly paused fixtures used a direct token path.
            # Explicit resume never initializes a missing attempt.
            io.require("tasks" not in plan and os.path.lexists(TEMP / (PREFIX + resume)),
                       "No matching synthetic attempt")
            return TEMP, resume

    io.private(root)
    token = io.read(reservation).decode()
    io.require(re.fullmatch("[0-9a-f]{32}", token), "Invalid synthetic reservation")
    io.require(resume is None or resume == token, "Different synthetic attempt")
    io.require({p.name for p in root.iterdir()} == {"attempt", PREFIX + token},
               "Ambiguous or incomplete synthetic reservation")
    return root, token


# ==============================================================================
#  4. Discard the monitor at each boundary and reopen only the same attempt
# ==============================================================================

def replay(factory, pause=None, resume=None):
    """Keep the verified prefix through process death and completed replays."""
    root, token = locate(factory(), resume)

    def reopen():
        return Fixture(factory(), root, token)

    while True:
        monitor = reopen()
        result = monitor.poll(pause)
        if result == pause or result in ("complete", "withheld"):
            break
        if result == "released":
            # Only the driver that witnessed a new release generates these
            # two separate events. A resume has no authority to replay work.
            index = monitor.sim.state["current"]
            for result in ("returned", "accounted"):
                reopen().supply(index, result)
                if result == pause:
                    break
            if result == pause:
                break

    view = reopen()
    # A final report may overlap a returning driver. It cannot issue work.
    with view.locked(wait=True):
        report = dict(result=result, simulated_order=view.sim.trace, verified=list(view.sim.state["done"]),
                      outstanding=view.sim.state["current"], unconfirmed_intent=view.intent,
                      phase=view.phase, plan_sha256=view.sim.pin)
        report.update(resume=token, fixture=str(view.root))
        if "tasks" in view.sim.plan:
            report["verified_tasks"] = {}
            for index in report["verified"]:
                task = view.sim.plan["tasks"][index]
                report["verified_tasks"][index] = dict(
                    stage=task["stage"], model=task["model"], group=task["group"],
                    needs=task["needs"], environment=task["environment"],
                    sha256=view.sim.checkpoints[index]["receipt"]["output"],
                )
            if result == "complete":
                last = report["verified"][-1]
                report["manifest"] = json.loads(view.sim.outputs[last])["manifest"]
        return report
