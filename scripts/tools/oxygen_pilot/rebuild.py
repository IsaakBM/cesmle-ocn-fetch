#!/usr/bin/env python3
# ==============================================================================
#  Rebuild future oxygen products by scenario, window and period
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Run the five models sequentially with the verified Phase 5 worker
#    - Validate members and ensemble statistics at 0.05 and 0.25 degrees
#    - Resume verified stages and replace products only with --apply
#
#  Local usage from the oxygen worktree
#    python3 scripts/tools/oxygen_pilot/rebuild.py plan
#    python3 scripts/tools/oxygen_pilot/rebuild.py package <new_directory>
#
#  Cluster usage from the private bundle
#    Submit rebuild.slurm.sh for the selected array indices.
#    Run python3 rebuild.py status to read saved receipts.
#
#  See docs/oxygen_rebuild.md for the release and recovery procedure.
# ==============================================================================

"""Prepare, validate and explicitly publish a single indexed oxygen group."""

import argparse
from contextlib import contextmanager, ExitStack
import fcntl
import json
import os
from pathlib import Path
import shutil
import tempfile

import netCDF4 as nc

import phase5 as p
import phase5_checkpoint as cp
from phase5_checkpoint import require
import rebuild_products as products
import rebuild_publish as publish
import rebuild_recovery as recovery


# ==============================================================================
# Configuration and bundle location
# ==============================================================================
HERE = Path(__file__).resolve().parent


# ==============================================================================
# Sequential model processing and validation on both grids
# ==============================================================================
def compute(group, bundle, root, logs, sb5, hashes, shapes, guard, context, restart):
    """Run each member once, then validate the complete ensemble on each grid."""
    paths = products.targets(sb5, group)
    files = {}
    metrics = {}
    for model in products.MODELS:
        guard()
        case = (model, *group)
        inputs = p.inputs(case, sb5)
        work = root / model
        raw = {}
        print("[START] Member", case, flush=True)
        metrics[model] = p.run_variant(
            work, logs / model, bundle / "candidate", case, inputs, shapes, hashes,
            verified=raw, stage_factory=restart.stages,
        )
        products.check_delta(inputs, raw["native"][0])
        rendered = products.projections(
            model,
            inputs,
            work,
            paths,
            [context, model, {k: restart.dependency(*entry) for k, entry in raw.items()}],
            group,
            shapes,
            guard,
            stage_factory=restart.stages,
        )
        for key in ("native", "quarter"):
            files[model + "/" + key] = raw[key]
        for res, (key, _) in products.GRIDS.items():
            files[model + "/" + key] = files[model + "/" + res] = rendered[key]

    # All five members share the same period-specific hindcast.
    base = inputs["base"]
    coverage = {}
    for res in products.GRIDS:
        members = {m: files[m + "/" + res][0] for m in products.MODELS}
        stamps = {m: restart.dependency(*files[m + "/" + res]) for m in products.MODELS}

        def validate(path, key):
            with nc.Dataset(path) as ds:
                if key == "wet":
                    require(ds.source_hindcast == str(base), "Incorrect mask baseline")
                else:
                    p.verify_time(ds, group[1], group[2], True)

        def produce(work):
            result = products.ensemble(
                work,
                bundle / products.BUILDER,
                group,
                res,
                members,
                paths,
                base,
                logs / (res + ".log"),
            )
            lookup = {k: v[0] for k, v in files.items()}
            lookup.update({res + "/" + k: p.one(work / k) for k in keys})
            coverage[res] = products.validate_group(group, res, lookup, base, paths)
            return result

        keys = (*products.STATS, "wet")
        stages = restart.stages(cp.private_dir(root / res), [context, res, stamps], validate, guard)
        metrics[res] = stages.step("ensemble", keys, produce)
        files.update({res + "/" + k: v for k, v in stages.files.items()})
        if stages.reused:
            coverage[res] = products.validate_group(
                group, res, {k: v[0] for k, v in files.items()}, base, paths
            )
    guard()
    require(set(files) == set(paths), "Missing output")
    for path, expected in {path: stamp for path, stamp in files.values()}.items():
        require(cp.fingerprint(path) == expected, f"Changed during validation: {path}")
    return files, dict(metrics=metrics, coverage=coverage)


# ==============================================================================
# Phase 5 release requirements and production bundle contents
# ==============================================================================
PILOT = Path.home() / "oxygen-phase5-d36df05.kyU6TXde"
PILOT_JOB = "1366751"
PILOT_PIN = "1c49ab94b8d8c4d85521c99aff2f24d275b08e2c49177c6e8c818ed5bd926b6b"
SLOT_LIMITS = (1, 2, 3, 4)
EXCLUDED = {"hpc-09", "hpc-11", "hpc-17"}
FILES = (
    "rebuild.py", "rebuild_products.py", "rebuild_publish.py", "rebuild.slurm.sh",
    "rebuild_recovery.py", recovery.ARCHIVE,
)


# ==============================================================================
# Bundle preparation and verification of the pilot results
# ==============================================================================
def code(bundle):
    """Fingerprint the pilot workers, production scripts and ensemble builder."""
    return {**p.fingerprints(bundle), **{n: p.sha(bundle / n) for n in (*FILES, products.BUILDER)}}


def package(folder):
    """Freeze the workers and print the bundle digest required by each task."""
    p.package(folder)
    for name in FILES:
        shutil.copyfile(HERE / name, folder / name)
    shutil.copyfile(HERE.parent / products.BUILDER, folder / products.BUILDER)
    for name in ("rebuild.slurm.sh", products.BUILDER):
        p.command("bash", "-n", str(folder / name))
    print("O2_BUNDLE_SHA256=" + cp.digest(code(folder)))


def verify_pilot(folder, job, pin, files, accounting):
    """Match Slurm accounting and all six comparisons to the pinned preflight."""
    if accounting:
        require(accounting.splitlines() == [f"{job}|COMPLETED|0:0"], "Phase 5 Slurm success unverified")
    manifest = folder / "preflight.json"
    report = folder / ("run-" + job)
    require(
        p.sha(manifest) == pin and (report / "COMPLETE").read_text().strip() == job,
        "Phase 5 preflight or completion marker mismatch",
    )
    saved = json.loads(manifest.read_text())
    summary_path = report / "summary.json"
    summary = json.loads(summary_path.read_text())
    receipts = []
    require(
        summary["job"] == job
        and summary["node"] == p.NODE
        and summary["preflight"] == pin
        and summary["revisions"] == saved["revisions"]
        and len(summary["comparisons"]) == 6
        and saved["cases"] == [list(case) for case in p.CASES],
        "Wrong Phase 5 report",
    )
    for name in (
        "phase5_checkpoint.py",
        "candidate/" + p.ADD,
        "candidate/" + p.DELTA,
        "candidate/oxygen_transfer.py",
    ):
        require(saved["files"][name] == files[name], "Candidate differs from Phase 5: " + name)
    for i, row in enumerate(summary["comparisons"]):
        case = f"case-{i}"
        receipt = cp.load(folder / "checkpoints" / case / "passed.json")
        receipts.append(receipt)
        require(
            row == json.loads((report / case / "result.json").read_text())
            and row == dict(receipt["row"], original_job=receipt["job"])
            and row["case"] == saved["cases"][i]
            and set(row["verified"]) == set(products.SHAPES)
            and all(v["finite"] > 0 for v in row["verified"].values())
            and row["runs"]["reference"]["diagnostics"] == row["runs"]["candidate"]["diagnostics"],
            f"Phase 5 comparison {i} incomplete",
        )
    require(summary == json.loads(summary_path.read_text()), "Phase 5 summary changed")
    return recovery.check_accounting(job, pin, accounting, summary_path, receipts)


# ==============================================================================
# Shared slots, scratch ownership and destination checks
# ==============================================================================
@contextmanager
def slot(locks, limit):
    """Hold one shared slot for the lifetime of this group."""
    require(limit in SLOT_LIMITS, "Choose one to four slots")
    with ExitStack() as stack:
        for index in range(limit):
            try:
                stack.enter_context(cp.exclusive(cp.private_dir(locks / f"slot-{index}")))
            except BlockingIOError:
                continue
            break
        else:
            raise RuntimeError("All rebuild slots are occupied")
        yield


def release_scratch(state, scratch, job, context):
    """Remove only the workspace identified by this group's verified pointer."""
    pointer = state / "workspace.json"
    if pointer.exists():
        path = Path(cp.load(pointer)["path"])
        if os.path.lexists(path):
            require(cp.workspace(state, scratch, job, context) == path, "Wrong workspace")
            shutil.rmtree(path)
        pointer.unlink()


def check_layout(paths, group):
    # A second filename for this period would leave a stale member visible.
    """Reject competing member or statistic files for the same period."""
    for key, path in paths.items():
        if key.split("/")[-1] in ("native", "quarter", "wet"):
            continue
        if path.parent.is_dir():
            token = group[2]
            matches = [
                f
                for f in path.parent.iterdir()
                if f.suffix == ".nc" and (not token or ("_" + p.tag(token)) in f.name)
            ]
            require(all(f == path for f in matches), f"Competing filename in {path.parent}")


def workspace(state, scratch, job, context, limit=2):
    """Resume the group's own workspace or allocate one within the shared limit."""
    require(limit in SLOT_LIMITS, "Invalid workspace limit")
    # Wait only for another worker to finish registering its pointer.
    # Use the original lock so earlier kits see the same critical section.
    with (state.parent / "pilot.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        occupied = [
            folder
            for folder in state.parent.iterdir()
            if folder.name.startswith("group-") and (folder / "workspace.json").exists()
        ]
        require(
            state in occupied or len(occupied) < limit,
            "Resume retained groups first: " + ", ".join(f.name for f in occupied),
        )
        return cp.workspace(state, scratch, job, context)


# ==============================================================================
# Group checkpoints, validation and optional publication
# ==============================================================================
def run_group(
    index, bundle, sb5, scratch, state, job, identity, inventory, shapes,
    apply=False, reserve=0, workspace_limit=2,
):
    """State is private to one period. The caller holds a shared-filesystem group lock."""
    group = products.GROUPS[index]
    paths = products.targets(sb5, group)
    context = cp.digest([identity, index, group, shapes, str(sb5)])
    original = recovery.original_group(state, index, group, context, shapes, sb5)
    restart = recovery.Recovery(original)
    if original:
        context = original[0]["context"]
        require(apply, "Use the existing group 8 validation. Do not replace it.")

    def matching_inventory(current):
        return recovery.prior_inventory(current) if original else current

    intent = state / "intent.json"
    journal = state / "publishing.json"
    # Resolve a prior switch before comparing destinations with the original inventory.
    if journal.exists():
        require(apply, "An interrupted publication needs explicit recovery")
    if (state / "published.json").exists() or journal.exists():
        if publish.recover(paths, state, context):
            check_layout(paths, group)
            saved = cp.load(intent)
            require(
                saved["context"] == context and saved["inputs"] == matching_inventory(inventory()),
                "Published inputs or code changed",
            )
            release_scratch(state, scratch, job, context)
            print("[SKIP] Already published and verified", group)
            return
    check_layout(paths, group)
    inputs = inventory()
    if intent.exists():
        saved = cp.load(intent)
        require(saved["context"] == context and saved["inputs"] == matching_inventory(inputs), "Inputs or code changed")
        before = publish.snapshot(paths)
        require(publish.same_snapshot(before, saved["before"]), "Destination changed since group started")
    else:
        before = publish.snapshot(paths)
        cp.save(intent, dict(context=context, inputs=inputs, before=before))
    hashes = inputs["input_sha256"]

    def guard():
        require(cp.digest(code(bundle)) == identity, "Rebuild code changed")
        for name, record in inputs["inputs"].items():
            require(p.identity(Path(name)) == record[0], "Changed source " + name)

    def final_checks():
        guard()
        require(
            all(p.sha(Path(path)) == digest for path, digest in hashes.items()),
            "Input content changed",
        )
        check_layout(paths, group)

    guard()
    if original:
        require((state / "workspace.json").is_file(), "Original scratch pointer missing")
    private = workspace(state, scratch, job, context, workspace_limit)
    attempt = Path(tempfile.mkdtemp(prefix="attempt-" + job + "-", dir=state))
    files, report = compute(
        group, bundle, private, attempt, sb5, hashes, shapes, guard, context, restart
    )
    final_checks()
    expected = {k: stamp[1] for k, (_, stamp) in files.items()}
    report.update(
        group=group,
        job=job,
        code=identity,
        outputs=expected,
        pending_exports=[
            str(paths[k]) for k in paths if k.endswith(("/0p05", "/0p25", *products.STATS))
        ],
    )
    if original:
        previous = original[1]
        require(
            previous["outputs"] == expected and previous["coverage"] == report["coverage"],
            "Recovered products differ from the original validation",
        )
        report["validated_job"] = previous["job"]
        report["validated_code"] = previous["code"]
    else:
        cp.save(state / "validated.json", report)
    if not apply:
        print("[INFO ] VALIDATED ONLY. Retained private checkpoints for promotion.", group)
        return
    # Larger arrays share the destination during staging. Check free space
    # inside the lock so simultaneous copies cannot spend the same headroom.
    with ExitStack() as stack:
        if workspace_limit > 2:
            lock = stack.enter_context((state.parent / "staging.lock").open("a"))
            fcntl.flock(lock, fcntl.LOCK_EX)
        # Count both the downscaled files and the separate curated copies.
        require(
            shutil.disk_usage(sb5).free > sum(s[0][2] for _, s in files.values()) + reserve,
            "Insufficient destination storage for verified staging",
        )
        publish.publish(
            paths,
            {k: v[0] for k, v in files.items()},
            expected,
            before,
            state,
            context,
            final_checks,
            report,
        )
    release_scratch(state, scratch, job, context)
    print("[WRITE] PUBLISHED and verified", group, "Downstream exports pending")


# ==============================================================================
# Slurm allocation and cluster preflight
# ==============================================================================
def check_sb5_mount(path):
    """Trigger the automount before checking the filesystem serving this directory."""
    p.command("stat", "-L", str(path))
    types = p.command("findmnt", "-n", "-T", str(path), "-o", "FSTYPE").splitlines()
    # GRIT may report the automounter followed by the mounted NFS volume.
    if types[:1] == ["autofs"]:
        types = types[1:]
    require(types in (["nfs"], ["nfs4"]), f"Expected SB5 NFS mount at {path}")


def allocation(env, index, host, folder):
    """Check the scheduled task and its resources before opening any inputs."""
    require(
        0 <= index < len(products.GROUPS)
        and env["SLURM_ARRAY_TASK_ID"] == str(index)
        and env["SLURM_JOB_ID"].isdecimal()
        and env["SLURM_ARRAY_JOB_ID"].isdecimal()
        and env["SLURM_JOB_PARTITION"] == "grit_nodes"
        and int(env["SLURM_CPUS_PER_TASK"]) >= 2
        and int(env["SLURM_MEM_PER_NODE"]) >= 512 * 1024
        and Path(env["SLURM_SUBMIT_DIR"]).resolve() == folder
        and host.startswith("hpc-")
        and host.split(".")[0] not in EXCLUDED,
        "Unexpected rebuild allocation",
    )


def run(args):
    """Verify the private bundle and pilot results before acquiring group locks."""
    require(
        __debug__
        and Path.cwd().resolve() == HERE
        and HERE.parent == Path.home().resolve()
        and HERE.name.startswith("oxygen-rebuild-"),
        "Use private bundle under HOME",
    )
    cp.private_dir(HERE)
    allocation(os.environ, args.index, p.command("hostname", "-f"), HERE)
    files = code(HERE)
    identity = cp.digest(files)
    require(os.environ.get("O2_BUNDLE_SHA256") == identity, "Missing or changed bundle digest")
    require(args.slots in SLOT_LIMITS, "Invalid concurrency")
    if args.slots > 2:
        require(
            args.apply and getattr(args, "capacity_reviewed", False) and args.index != 8,
            "Higher concurrency requires the reviewed remaining array",
        )
    require(
        args.apply or int(os.environ["SLURM_ARRAY_TASK_COUNT"]) <= args.slots,
        "Limit validation-only arrays to the number of slots to bound retained scratch",
    )
    job = os.environ["SLURM_JOB_ID"]
    accounting = recovery.accounting(PILOT_JOB)
    verify_pilot(PILOT, PILOT_JOB, PILOT_PIN, files, accounting)
    scratch = p.scratch_root()
    check_sb5_mount(p.SB5 / "downscaled")
    require(
        p.SB5.resolve(strict=True) == p.SB5
        and (p.SB5 / "downscaled").is_dir()
        and (p.SB5 / "ocean_downscaling_products/future").is_dir(),
        "Check SB5 mounts",
    )
    require(all(shutil.which(n) for n in ("bash", "cdo", "rsync")), "Missing worker dependencies")
    p.command("cdo", "-V")
    common = cp.private_dir(Path.home() / ".oxygen-rebuild")
    state = cp.private_dir(common / f"group-{args.index:03d}")
    cases = [(m, *products.GROUPS[args.index]) for m in products.MODELS]

    def inventory():
        return json.loads(json.dumps(p.inventory(cases)))

    with slot(common, args.slots), cp.exclusive(state):
        # Keep the SB5 automount active across long scratch-only stages.
        mount = os.open(p.SB5, os.O_RDONLY | os.O_DIRECTORY)
        try:
            run_group(
                args.index,
                HERE,
                p.SB5,
                scratch,
                state,
                job,
                identity,
                inventory,
                products.SHAPES,
                apply=args.apply,
                reserve=32 * p.GIB,
                workspace_limit=max(2, args.slots),
            )
        finally:
            os.close(mount)


# ==============================================================================
# Read-only progress reports
# ==============================================================================
def recorded(state, group):
    """Offline receipt status. No Slurm query or product reads."""
    if (state / "publishing.json").exists():
        cp.load(state / "publishing.json")
        return "switch-or-cleanup", "-"
    for name in ("published", "validated"):
        path = state / (name + ".json")
        if path.exists():
            receipt = cp.load(path)
            report = receipt["report"] if name == "published" else receipt
            require(
                tuple(report["group"]) == group and len(report["outputs"]) == 38,
                f"Wrong or incomplete receipt: {path}",
            )
            return name, report["job"]
    return ("started" if (state / "intent.json").exists() else "unstarted"), "-"


def status(common):
    """Summarize recorded progress without opening the NetCDF products."""
    counts = {}
    for index, group in enumerate(products.GROUPS):
        name, job = recorded(common / f"group-{index:03d}", group)
        counts[name] = counts.get(name, 0) + 1
        if name != "unstarted":
            scenario, window, token = group
            print(index, scenario, window, token or "whole", name, job, sep="\t")
    print("Recorded groups", json.dumps(counts, sort_keys=True))


# ==============================================================================
# Command-line entry point
# ==============================================================================
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action")
    commands.add_parser("plan")
    commands.add_parser("status", help="Read local receipts without contacting Slurm or SB5")
    commands.add_parser("package").add_argument("directory", type=Path)
    worker = commands.add_parser("run")
    worker.add_argument("index", type=int)
    worker.add_argument("--slots", type=int, choices=(1, 2), default=1)
    worker.add_argument(
        "--apply", action="store_true", help="Replace validated products for this group"
    )
    args = parser.parse_args()
    if args.action == "package":
        package(args.directory)
    elif args.action == "status":
        status(Path.home() / ".oxygen-rebuild")
    elif args.action == "run":
        run(args)
    else:
        for i, (s, w, t) in enumerate(products.GROUPS):
            print(i, s, w, t or "whole", sep="\t")


if __name__ == "__main__":
    main()
