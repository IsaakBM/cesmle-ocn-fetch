#!/usr/bin/env python3
# ==============================================================================
#  Connect the frozen oxygen controllers to Slurm launcher interface 2
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Review the private evidence before use.
#
#  python3 -IB scripts/tools/oxygen_compatibility.py --help
#  Read a checked installation, audit and recovery kit. Write private diagnostics
#  outside the kit. Only an explicitly reviewed submission may reach Slurm.
#  See docs/oxygen_compatibility.md for the limits of the offline tests.
# ==============================================================================

"""Run one original oxygen submission controller. Default to its own preview."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import pwd
import re
import shutil
import subprocess
import sys
import tempfile


# ==============================================================================
#  1. Bind this integration to the reviewed kit and diagnostic launcher pair
# ==============================================================================

WORKER = "694c170534a94a373fa333aa3b9d44ff5c0808c6e678b83625ff707a8e23b4f6"
KIT = "oxygen-rebuild-" + WORKER[:12] + "-recovery-v3"
INVENTORY = "ca13b09da936206eb21383deb874f98a94786580abebfcda1e192bbb7f6cda56"
LAUNCHERS = {
    "submit_slurm.py": "4c33b68c276ae9172fe56dec4fe3e229d76373beb03d907eefa7ba0b0b9cc277",
    "run_slurm.py": "25889ec28b45ece51498370e190f5a52de40f3143680ab010c3d329c226c222d",
}
RECEIPT = "79f9081019fd57d2aa69f5afda8d560ad044a84d5ebe8d17b813a69ca410fafe"
LOCK = "2fccb7e96f99ba3fd1e63c19c9204fbfa38c18c1073b2c8832d6291421734b5b"
NODE_AUDIT = "3a67dc3900925f09f617f3980457762ac7f3c60b323f09e809720bcf163bc441"
CORE = "ocean-core"
CONTROLLERS = {"03": "03_submit_validation.sh", "04": "04_submit_rebuild.sh",
               "07": "07_submit_remaining.sh"}
REBUILD = "rebuild.slurm.sh"
REMAINING = "operations/remaining.slurm.sh"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(record):
    """Use the exact JSON encoding of phase5_checkpoint.digest."""
    return hashlib.sha256(json.dumps(record, sort_keys=True, allow_nan=False).encode()).hexdigest()


def checked(path, expected):
    require(path.is_file() and not path.is_symlink(), f"Expected a regular file at {path}")
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == expected, f"Changed file {path}")
    return raw


def private(directory):
    require(directory.is_dir() and directory.resolve(strict=True) == directory
            and directory.stat().st_uid == os.getuid() and not directory.stat().st_mode & 0o077,
            f"Use a private, absolute directory without symlinks at {directory}")


def check_kit(root):
    private(root)
    require(root == Path.home().resolve() / KIT, "Use the private recovery-v3 kit under HOME")
    raw = checked(root / "OPS_SHA256SUMS", INVENTORY)
    files = {}
    for line in raw.decode().splitlines():
        checksum, name = line.split("  ", 1)
        path = root / name
        require(path.resolve(strict=True) == path, "Unexpected link inside kit")
        checked(path, checksum)
        files[name] = checksum

    # The controller adds both of these directories to Python's import path.
    # A stale module or bytecode cache can bypass a source-only inventory.

    for directory in (root, root / "operations"):
        for entry in directory.iterdir():
            if entry.is_dir():
                require(entry.name != "__pycache__" and not any(entry.glob("__init__.*")),
                        f"Unexpected Python package or cache {entry}")
            elif entry.suffix in (".py", ".pyc", ".so"):
                require(str(entry.relative_to(root)) in files, f"Unlisted module {entry}")

    # The plan is covered by both inventories but is outside rebuild.code().

    workers = {}
    for line in checked(root / "SHA256SUMS", files["SHA256SUMS"]).decode().splitlines():
        checksum, name = line.split("  ", 1)
        require(checksum == files[name], "Disagreement between kit and worker inventories")
        if name != "plan.tsv":
            workers[name] = checksum
    require(digest(workers) == WORKER, "Wrong oxygen worker fingerprint")
    return files


# ==============================================================================
#  2. Accept only the controller's exact request, with its original group IDs
# ==============================================================================

def groups(text):
    """Expand bounded, increasing spans. Never sort, deduplicate or renumber."""
    result = []
    for item in text.split(","):
        require(re.fullmatch(r"(?:0|[1-9][0-9]{0,2})(?:-[1-9][0-9]{0,2})?", item),
                "Invalid group expression")
        ends = item.split("-")
        first, last = int(ends[0]), int(ends[-1])
        require(last < 153 and (len(ends) == 1 or first < last)
                and (not result or first > result[-1]), "Invalid group order or range")
        result.extend(range(first, last + 1))
    return result


def controller(args):
    remaining = args.controller == "07"
    require(bool(args.groups) == (args.controller == "04"), "Only 04 takes explicit groups")
    require(not args.submit or args.reviewed, "Submission requires explicit review")
    require(args.controller != "03" or not args.apply, "03 is validation only")
    require(remaining or not (args.capacity_reviewed or args.resume), "Only 07 can resume an array")
    command = [CONTROLLERS[args.controller]]
    selected = None
    if remaining:
        require(not args.submit or args.apply, "07 requires explicit publication approval")
        require(args.slots <= 2 or args.capacity_reviewed, "Missing capacity review")
    else:
        selected = groups(args.groups) if args.controller == "04" else [8]
        require(args.slots <= min(2, len(selected)) and len(selected) <= 12, "Invalid batch size")
        require(args.apply or len(selected) <= args.slots, "Too many validation workspaces")
        require(8 not in selected or selected == [8], "Keep group 8 separate")
        if args.controller == "04":
            command.append(args.groups)
    command.extend(["--slots", str(args.slots)])
    for flag in ("apply", "reviewed", "capacity_reviewed", "resume", "submit"):
        if getattr(args, flag):
            command.append("--" + flag.replace("_", "-"))
    return command, selected


def check_intent(selected, slots, plan_hash):
    """Read the intention saved under the controller's gate. Never write it."""
    path = Path.home() / ".oxygen-rebuild/remaining/current.json"
    require(path.is_file() and path.resolve(strict=True) == path, "Missing remaining array intent")
    saved = json.loads(path.read_bytes())
    state = saved["record"]
    plan = state["plan"]
    require(digest(state) == saved["sha256"] and digest(plan) == plan_hash
            and state == dict(plan=plan, array=None, verified=False, active={}, finished={}, halted=None)
            and plan["kit"] == INVENTORY and plan["worker"] == WORKER
            and plan["groups"] == selected and plan["slots"] == slots
            and plan["capacity_reviewed"] is (slots > 2), "Changed or stale array intent")


def translate(argv, selected, slots, apply):
    """Match the original sbatch grammar before removing the legacy export."""
    require(argv[:2] == ["--parsable", "--export=ALL"] and len(argv) >= 6,
            "Unexpected sbatch invocation")
    remaining = selected is None
    script = REMAINING if remaining else REBUILD
    tail = ["--slots", str(slots)] + (["--apply"] if apply else [])
    require(argv[3:] == [script, *tail], "Unexpected worker or worker arguments")
    match = re.fullmatch(r"--array=([0-9,-]+)%" + str(slots), argv[2])
    require(match, "Unexpected array or throttle")
    indices = groups(match[1])
    expanded = ",".join(map(str, indices))
    require(1 <= slots <= len(indices), "Launcher cannot preserve this throttle")
    require(os.environ.get("O2_BUNDLE_SHA256") == WORKER, "Wrong worker pin")
    settings = {"O2_BUNDLE_SHA256": WORKER}
    if remaining:
        require(apply and slots <= 4 and 8 not in indices, "Invalid remaining array")
        spans = match[1].split(",")
        for left, right in zip(spans, spans[1:]):
            require(int(left.split("-")[-1]) + 1 < int(right.split("-")[0]),
                    "Expected compact spans from the remaining controller")
        plan_hash = os.environ.get("O2_PLAN_SHA256")
        check_intent(indices, slots, plan_hash)
        settings["O2_PLAN_SHA256"] = plan_hash
    else:
        require(indices == selected and expanded == match[1] and "O2_PLAN_SHA256" not in os.environ,
                "Unexpected manual request")
    return script, tail, f"{expanded}%{slots}", settings


# ==============================================================================
#  3. Make one filtered request while the controller still holds its locks
# ==============================================================================

def resources(root, script, passed, eligible):
    """Read the workflow exclusions and resource contract from the pinned script."""
    directives = [line.split()[1] for line in (root / script).read_text().splitlines()
                  if line.startswith("#SBATCH ")]
    exclusions = next(item.split("=")[1].split(",") for item in directives
                      if item.startswith("--exclude="))
    allowed = set(eligible)
    require(1 <= len(allowed) <= 2 and len(allowed) == len(eligible) and allowed <= set(passed)
            and allowed.isdisjoint(exclusions), "Select audited, eligible oxygen nodes")
    excluded = set(exclusions) | (set(passed) - allowed)
    fixed = {"--nodes=1", "--ntasks=1", "--array=0-0%1"}
    options = [item for item in directives if item not in fixed and not item.startswith("--exclude=")]
    return [*options, "--exclude=" + ",".join(sorted(excluded))]


def relay(argv, selected, slots, apply, options, passed, eligible, work):
    """Only the transient sbatch executable created for this controller calls here."""
    root = Path.cwd()
    work = Path(work)
    private(work)
    require(os.environ.get("OXYGEN_CONTROLLER_PID") == str(os.getppid()),
            "Only the selected controller may request submission")
    files = check_kit(root)
    script, tail, array, settings = translate(argv, selected, slots, apply)
    command = ["bash", str(root / script), *tail]
    record = dict(environment=CORE, command=command, worker_sha256=files[script], settings=settings)
    raw = json.dumps(record, sort_keys=True).encode()
    path = work / "settings.json"
    with path.open("xb") as stream:
        stream.write(raw)

    # Only the real, separately located scheduler tools are visible to the
    # shared launcher. Never retry, even when stdout or the exit status is lost.

    for name, expected in LAUNCHERS.items():
        checked(work / name, expected)
    request = [sys.executable, "-EsB", str(work / "submit_slurm.py"), *options,
               *resources(root, script, passed, eligible), "--submit-dir", str(root),
               "--chdir", str(work), "--array", array, "--check-child",
               "--settings", str(path), "--settings-sha256", hashlib.sha256(raw).hexdigest(),
               "--submit", "--environment", CORE, "--", *command]
    scheduler = Path(sys.argv[0]).parent / "scheduler"
    env = dict(HOME=str(Path.home()), PATH=str(scheduler), TMPDIR=str(work))
    result = subprocess.run(request, env=env, stdout=subprocess.PIPE)
    require(result.returncode == 0 and re.fullmatch(rb"[1-9][0-9]*(;[A-Za-z0-9_.-]+)?\n", result.stdout),
            "Unconfirmed submission. Reconcile with Slurm before any further action.")
    sys.stdout.buffer.write(result.stdout)


def link_tool(directory, source):
    require(source.is_file() and os.access(source, os.X_OK), f"Missing executable {source}")
    (directory / source.name).symlink_to(source.resolve(strict=True))


def controller_path(directory, tools, slurm, parameters):
    """No other PATH component can supply an unfiltered sbatch on failure."""
    for name in ("python3", "bash", "cdo", "rsync"):
        link_tool(directory, tools / name)
    for name in ("sacct", "squeue", "sinfo"):
        link_tool(directory, slurm / name)
    for name in ("dirname", "sha256sum", "stat", "findmnt", "hostname", "df", "id"):
        source = shutil.which(name, path="/usr/bin:/bin:/usr/sbin:/sbin")
        require(source, f"Missing system command {name}")
        link_tool(directory, Path(source))
    shim = directory / "sbatch"
    body = "raise SystemExit('Preview cannot submit')"
    if parameters is not None:
        scheduler = directory / "scheduler"
        scheduler.mkdir(mode=0o700)
        for name in ("sbatch", "sinfo"):
            link_tool(scheduler, slurm / name)
        body = ("import runpy\n"
                f"relay = runpy.run_path({str(Path(__file__).resolve())!r})['relay']\n"
                f"parameters = {parameters!r}\n"
                "relay(sys.argv[1:], *parameters)")
    shim.write_text(f"#!{sys.executable} -I\nimport sys\nsys.dont_write_bytecode = True\n{body}\n")
    shim.chmod(0o700)


# ==============================================================================
#  4. Verify the submit host before loading any oxygen controller imports
# ==============================================================================

def prepare(args, work):
    for name, expected in LAUNCHERS.items():
        (work / name).write_bytes(checked(args.launchers / name, expected))
    sys.path.insert(0, str(work))
    import run_slurm as batch
    import submit_slurm as submit

    args.receipt = RECEIPT
    args.work = work
    args.submit_dir = args.chdir = None
    batch.resolve_paths(args)
    activate, record = batch.checked_launcher(args)
    require(record["hashes"]["pixi.lock"] == batch.sha256(args.release / "pixi.lock") == LOCK,
            "Wrong software lock")
    passed = submit.verified_nodes(args.evidence, NODE_AUDIT, args.release.name, RECEIPT, LOCK)
    require(any(platform.node() in (node, node.split(".")[0]) for node in passed),
            "Submission host is outside the release audit")
    require(not batch.assigned_cpu_features()["missing_v2_flags"], "Incompatible submission CPU")
    env = activate(args.release, CORE)
    with (work / "controller.log").open("x") as log:
        batch.preflight(env, record["packages"][CORE], {}, log)
    options = ["--evidence", str(args.evidence), "--evidence-sha256", NODE_AUDIT,
               "--receipt", RECEIPT]
    for key in ("source", "release", "pixi", "work"):
        options.extend(["--" + key, str(getattr(args, key))])
    return env, options, sorted(passed)


def run(args):
    command, selected = controller(args)
    home = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve(strict=True)
    root = home / KIT
    require(Path.home().resolve() == home, "Unexpected HOME")
    check_kit(root)
    private(args.work)
    require(not any(p.name.startswith(("oxygen-rebuild-", "oxygen-phase5-"))
                    for p in (args.work, *args.work.parents)), "Keep diagnostics outside oxygen kits")
    for location in (home / ".oxygen-rebuild", args.release, args.source, args.evidence, Path("/tmp")):
        location = location.resolve()
        require(args.work != location and location not in args.work.parents, "Unsafe work root")
    state = home / ".oxygen-rebuild/group-008"
    if args.submit and selected == [8] and not args.apply:
        require(not os.path.lexists(state), "Group 8 validation requires fresh state")

    work = Path(tempfile.mkdtemp(prefix="oxygen-", dir=args.work))
    print(f"Private controller diagnostics {work}", file=sys.stderr)
    os.environ.clear()
    os.environ.update(HOME=str(home), PATH="/usr/local/bin:/usr/bin:/bin", TMPDIR=str(work),
                      OCEAN_PIXI=str(args.pixi), LC_ALL="C.UTF-8", OMP_NUM_THREADS="1",
                      OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    env, options, passed = prepare(args, work)
    resources(root, REMAINING if selected is None else REBUILD, passed, args.eligible)
    parameters = None
    if args.submit:
        parameters = (selected, args.slots, args.apply, options, passed, args.eligible, str(work))

    tools = Path(env["CONDA_PREFIX"]) / "bin"
    with tempfile.TemporaryDirectory(dir=work) as directory:
        controller_path(Path(directory), tools, args.slurm_bin, parameters)
        env.update(PATH=directory, PWD=str(root))

        # Both the original Bash wrapper and this shell exec their successors.
        # The controller retains the same PID until its locks are released.

        print("The kit's [PREVIEW] is internal. Never run its sbatch line directly.", file=sys.stderr)
        start = 'export OXYGEN_CONTROLLER_PID=$$ && exec bash "$@"'
        subprocess.run([str(tools / "bash"), "-c", start, "oxygen", *command],
                       env=env, cwd=root, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for key in ("launchers", "source", "release", "evidence", "pixi", "work", "slurm-bin"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--eligible", action="append", required=True, metavar="FULL_NODE_NAME",
                        help="One audited capacity candidate per occurrence, up to two")
    parser.add_argument("controller", choices=CONTROLLERS,
                        help="03 fresh validation, 04 bounded groups, 07 remaining groups")
    parser.add_argument("groups", nargs="?", help="Increasing indices or spans for 04 only")
    parser.add_argument("--slots", type=int, choices=range(1, 5), default=1)
    for flag in ("apply", "reviewed", "capacity-reviewed", "resume"):
        parser.add_argument("--" + flag, action="store_true")
    parser.add_argument("--submit", action="store_true",
                        help="Live operation requiring separate approval and controller checks")
    args = parser.parse_args()
    for value in vars(args).values():
        if isinstance(value, Path) and not value.is_absolute():
            parser.error("Use absolute paths")
    sys.dont_write_bytecode = True
    os.umask(0o077)
    run(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit(f"Oxygen controller stopped — {exc}")
