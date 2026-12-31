#!/usr/bin/env python3
# ==============================================================================
#  Reproduce the oxygen array admission boundary with disposable local state
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. This diagnostic cannot authorize production.
#
#  python3 -IB scripts/tools/oxygen_validation.py
#  Set OXYGEN_TEST_KIT and OXYGEN_TEST_LAUNCHERS as in docs/oxygen_validation.md.
#  Read pinned local code and inventories. Write ephemeral fixtures and print
#  JSON observations. Exit 2 for unsafe admission, 1 for an invalid experiment.
#  Importing this module performs no checks and creates no files.
# ==============================================================================

"""Replay the pinned admission logic without a scheduler, worker or publisher."""

from collections import Counter
from contextlib import ExitStack, contextmanager, redirect_stdout
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from types import ModuleType, SimpleNamespace
from unittest.mock import patch


# ==============================================================================
#  1. Read exact local bytes before loading any project code
# ==============================================================================

TOOLS = Path(__file__).resolve().parent
ADAPTER = "00b7e55b36f9d1b9b612730ccbfa30690044fab8a5ea51894f208809eed6aeb0"
ARCHIVE = "5cb24d68f38d2b892897064ba0c9e03bf3079ef7f97ff16b6469f8d39fffeb05"
GROUPS = [2, 9, 152]
ARRAY = "501"
RUNNING = "501_2|RUNNING|0:0"
FAILED = "501_152|FAILED|1:0"
AFTER_FAILURE = FAILED + "\n" + RUNNING


def require(condition, message):
    if not condition:
        raise ValueError(message)


def checked(path, digest):
    require(path.resolve(strict=True) == path and path.is_file(), f"Unexpected path {path}")
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == digest, f"Changed file {path.name}")
    return raw


def module(name, raw, dependencies=None):
    """Execute verified source in memory, without adding kit directories to sys.path."""
    result = ModuleType(name)
    result.__file__ = f"<verified-{name}>"
    with patch.dict(sys.modules, dependencies or {}):
        exec(compile(raw, name + ".py", "exec"), vars(result))
    return result


def baseline():
    adapter = module("oxygen_compatibility", checked(TOOLS / "oxygen_compatibility.py", ADAPTER))
    kit = Path(os.environ["OXYGEN_TEST_KIT"]).resolve(strict=True)
    scripts = Path(os.environ["OXYGEN_TEST_LAUNCHERS"]).resolve(strict=True)
    require(kit.name == adapter.KIT, "Expected extracted recovery-v3 directory")
    checked(kit.with_suffix(".tar.gz"), ARCHIVE)
    launchers = {key: checked(scripts / key, pin) for key, pin in adapter.LAUNCHERS.items()}
    checked(scripts.parent / "environments/ocean-downscaling/pixi.lock", adapter.LOCK)
    batch = module("run_slurm", launchers["run_slurm.py"])
    require(batch.LAUNCHER_INTERFACE == 2, "Wrong launcher interface")

    inventory = checked(kit / "OPS_SHA256SUMS", adapter.INVENTORY)
    files = {}
    for line in inventory.decode().splitlines():
        pin, name = line.split("  ", 1)
        files[name] = checked(kit / name, pin)
    workers = {}
    for line in files["SHA256SUMS"].decode().splitlines():
        pin, name = line.split("  ", 1)
        require(hashlib.sha256(files[name]).hexdigest() == pin, "Worker inventory mismatch")
        workers[name] = pin
    require(len(files) == 45 and len(workers) == 17, "Incomplete inventory")
    del workers["plan.tsv"]
    require(adapter.digest(workers) == adapter.WORKER, "Changed worker")

    # Use only checkpoint I/O and pure path construction. Scientific libraries
    # are empty stand-ins. Neither rebuild.py nor its publisher is imported.

    deps = {name: ModuleType(name) for name in ("netCDF4", "numpy")}
    cp = deps["phase5_checkpoint"] = module("phase5_checkpoint", files["phase5_checkpoint.py"], deps)
    deps["phase5"] = module("phase5", files["phase5.py"], deps)
    products = module("rebuild_products", files["rebuild_products.py"], deps)
    plan = [f"{i}\t{s}\t{w}\t{t or 'whole'}" for i, (s, w, t) in enumerate(products.GROUPS)]
    require(plan == files["plan.tsv"].decode().splitlines() and len(plan) == 153, "Changed plan")
    coverage = {grid: list(csv.DictReader(io.StringIO(
        files[f"operations/trial/coverage-{grid}.csv"].decode()))) for grid in products.GRIDS}
    return SimpleNamespace(adapter=adapter, batch=batch, cp=cp, products=products, coverage=coverage,
                           inventory=inventory, controller=files["operations/remaining.py"])


def catalogue(verified):
    """Construct only relative names. Never probe any real file or infer its presence."""
    root = Path("catalogue")
    rows = []
    families = Counter()
    for i, group in enumerate(verified.products.GROUPS):
        families[verified.products.p.mode(group[2])] += 1
        targets = verified.products.targets(root, group)
        require(len(targets) == 38, "Incomplete group")
        for key, path in sorted(targets.items()):
            relative = path.relative_to(root)
            require(".." not in relative.parts and relative.suffix == ".nc", "Unsafe mapping")
            rows.append([i, key, relative.as_posix()])
    require(families == dict(whole=9, seasonal=36, monthly=108), "Changed group counts")
    require(len({row[2] for row in rows}) == 5814, "Duplicate or missing destination")
    return rows


# ==============================================================================
#  2. Keep every writable path inside a newly created local fixture
# ==============================================================================

def local_base():
    base = Path(os.environ.get("TMPDIR", "/var/tmp")).resolve(strict=True)
    require(str(base) in ("/var/tmp", "/private/var/tmp") or
            re.fullmatch(r"/private/var/folders/[\w-]+/[\w-]+/T", str(base)),
            "Expected local system temporary storage")
    return base


def offline_only(argv):
    require(not argv, "No arguments, publication flags or state paths are accepted")
    require(not any(key.startswith(("SLURM_", "SBATCH_", "O2_")) for key in os.environ),
            "Remove inherited scheduler and oxygen settings")


@contextmanager
def fixture(verified):
    """The only task entry point is wired to a marker and simulated services."""
    with ExitStack() as stack:
        yield Replay(verified, stack)


class Replay:
    def __init__(self, verified, stack):
        temp = stack.enter_context(tempfile.TemporaryDirectory(
            dir=local_base(), prefix="oxygen-offline-"))
        root = Path(temp)
        stack.enter_context(patch.dict(os.environ, {"HOME": temp, "PATH": "", "TMPDIR": temp},
                                      clear=True))
        stack.enter_context(patch.object(subprocess, "Popen", side_effect=AssertionError(
            "No child processes")))
        self.cp = verified.cp
        self.batch = verified.batch
        self.markers = []
        self.queries = []
        self.home = root
        self.state = root / ".oxygen-rebuild"
        self.path = self.state / "remaining/current.json"
        self.cp.private_dir(self.state)
        self.cp.private_dir(self.path.parent)
        self.work = root / "diagnostic"
        self.work.mkdir(mode=0o700)
        (root / "OPS_SHA256SUMS").write_bytes(verified.inventory)

        adapter = verified.adapter
        common = SimpleNamespace(
            ROOT=root, STATE=self.state, PIN=adapter.WORKER, cp=self.cp, require=require,
            folder=lambda i: self.state / f"group-{i:03d}", b=verified.products,
            p=SimpleNamespace(command=self.command, sha=lambda path: self.cp.fingerprint(path)[1]),
            r=SimpleNamespace(SLOT_LIMITS=(1, 2, 3, 4), allocation=lambda *a: None,
                              run=lambda args: self.markers.append(args.index)))
        manage = SimpleNamespace(check_storage=lambda slots: None, audit=lambda *a, **kw: None)
        self.controller = module("remaining", verified.controller, {"common": common, "manage": manage})
        self.controller.published = lambda i: self.cp.digest(["synthetic", i])
        self.prepare_handoff(adapter)

    def prepare_handoff(self, adapter):
        plan = dict(groups=GROUPS, slots=1, worker=adapter.WORKER, kit=adapter.INVENTORY,
                    capacity_reviewed=False, prior={}, recheck=[], token=self.home.name,
                    reference=self.controller.published(8))
        intent = dict(plan=plan, array=None, verified=False, active={}, finished={}, halted=None)
        self.cp.save(self.path, intent)

        # Exercise the exact 07 translation as data only. Discard the returned
        # script and arguments. The launcher sees only an inert diagnostic file.

        pins = dict(O2_PLAN_SHA256=self.cp.digest(plan), O2_BUNDLE_SHA256=adapter.WORKER)
        with patch.dict(os.environ, pins):
            _, _, array, settings = adapter.translate(self.controller.request(GROUPS, 1)[1:],
                                                      None, 1, True)
        require(self.batch.array_spec(array) == "2,9,152%1" and settings == pins, "Wrong handoff")
        marker = self.work / "marker.py"
        marker.write_text("print('diagnostic only')\n")
        command = ["python3", str(marker)]
        record = dict(environment=adapter.CORE, command=command, settings=settings,
                      worker_sha256=self.batch.sha256(marker))
        path = self.work / "settings.json"
        path.write_text(json.dumps(record))
        path.chmod(0o600)
        self.args = SimpleNamespace(settings=path, settings_sha256=self.batch.sha256(path),
                                    work=self.work, command=command, environment=adapter.CORE)
        self.args.array = array
        self.args.batch_sha256 = self.args.job_name = self.args.chdir = None
        self.args.submit_dir = self.home
        self.args.expected_partition = "grit_nodes"
        self.cp.save(self.path, dict(intent, array=ARRAY))

    def read(self):
        return self.cp.load(self.path)

    def command(self, *args):
        if args == ("hostname", "-f"):
            return "hpc-offline"
        if args == ("sha256sum", "--quiet", "-c", "OPS_SHA256SUMS"):
            return ""
        require(args == ("sacct", "-XnP", "-j", ARRAY, "-o", "JobID,State,ExitCode"),
                "Unexpected external command")
        self.queries.append(self.rows)
        if isinstance(self.rows, Exception):
            raise self.rows
        return self.rows

    def preflight_failure(self):
        """Fail the first starting task, deliberately choosing the largest ID."""
        with patch.dict(os.environ, SLURM_ARRAY_TASK_ID="152", SLURM_JOB_NODELIST="untested"):
            self.batch.check_allocation("offline", {"host": "untested"})

    def task(self, index, rows):
        require(index in GROUPS, "Unexpected diagnostic task")
        require(self.path == self.home / ".oxygen-rebuild/remaining/current.json"
                and self.controller.c.STATE == self.state == self.home / ".oxygen-rebuild"
                and self.path.resolve(strict=True) == self.path, "Unexpected state")
        self.rows = rows
        settings = self.batch.verified_settings(self.args)["settings"]
        env = dict(settings, SLURM_SUBMIT_DIR=str(self.home), SLURM_JOB_PARTITION="grit_nodes",
                   SLURM_ARRAY_JOB_ID=ARRAY, SLURM_ARRAY_TASK_ID=str(index),
                   SLURM_ARRAY_TASK_COUNT=str(len(GROUPS)), SLURM_JOB_ID=str(600 + index))
        with patch.dict(os.environ, env), redirect_stdout(io.StringIO()):
            self.batch.check_context(self.args, {"array_task": str(index)})

            # The frozen task requires this boolean. Its only run target here
            # is an in-memory list append. No production worker is loaded.

            self.controller.task(SimpleNamespace(slots=1, apply=True))


# ==============================================================================
#  3. Compare observed handoffs with the required stop after a preflight failure
# ==============================================================================

def assess(verified):
    results = []
    cases = {
        "visible_failure": AFTER_FAILURE,
        "delayed_failure": RUNNING,
        "stale_running": "501_152|RUNNING|0:0\n" + RUNNING,
        "conflicting_states": "501_152|RUNNING|0:0\n501_152|COMPLETED|0:0\n" + RUNNING,
    }
    for case, rows in cases.items():
        with fixture(verified) as replay:
            try:
                replay.preflight_failure()
            except ValueError as error:
                require("Unverified Slurm allocation" in str(error), "Unexpected preflight error")
            else:
                raise ValueError("Preflight did not fail")
            require(not replay.read()["active"], "Unexpected preflight claim")
            try:
                replay.task(2, rows)
            except ValueError as error:
                require("501_152 FAILED" in str(error), "Unexpected admission error")
            early = replay.read()
            require(replay.queries == [rows], "Unexpected accounting query sequence")
            try:
                replay.task(9, FAILED + "\n501_9|RUNNING|0:0")
            except ValueError as error:
                require("Array stopped" in str(error) or "501_152 FAILED" in str(error),
                        "Unexpected late accounting error")
            final = replay.read()
            require(final["halted"] and 9 not in replay.markers, "Late failure ignored")
            results.append(dict(case=case, first_response=rows.splitlines(),
                                admitted=replay.markers, halted_before_update=early["halted"],
                                halted_at_end=final["halted"]))
    return results


def main():
    offline_only(sys.argv[1:])
    verified = baseline()
    rows = catalogue(verified)
    results = assess(verified)
    blocked = [row["case"] for row in results if row["admitted"]]
    print(json.dumps(dict(scope="offline marker only", worker=verified.adapter.WORKER,
                          destinations=len(rows), mapping_sha256=verified.cp.digest(rows),
                          results=results, unsafe_admission=blocked), indent=2))
    return 2 if blocked else 0


if __name__ == "__main__":
    sys.exit(main())
