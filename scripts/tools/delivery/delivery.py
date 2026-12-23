#!/usr/bin/env python3
# ==============================================================================
#  Prepare a private ocean data delivery
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Refresh selected NetCDF products, GeoTIFFs, Parquet tables and viewer COGs
#    - Reuse verified sources and switch the private catalogue after validation
#
#  See docs/ocean_delivery.md for usage and recovery.
# ==============================================================================

"""Run locally or inside one Slurm allocation. No shared product writes."""

import argparse
from concurrent.futures import ProcessPoolExecutor, wait, FIRST_COMPLETED
import csv
import json
import multiprocessing
import os
from pathlib import Path
import shutil
import tempfile
import uuid

from products import (
    HERE,
    RAW,
    b,
    build,
    c,
    exports,
    identity,
    p,
    product,
    published,
    require,
)

cp = c.cp


# ==============================================================================
# Inventory and checkpoint keys
# ==============================================================================


def recipe():
    """Invalidate checkpoints if a writer, validator or selection rule changes."""
    files = [
        HERE / "delivery.py",
        HERE / "products.py",
        Path(exports.__file__),
        Path(c.__file__),
        c.HERE / "time_audit.py",
        Path(b.__file__),
        Path(p.__file__),
        Path(cp.__file__),
    ]
    files.extend(exports.TOOLS / name for phase, name in exports.WORKERS.items() if phase != "csv")
    return cp.digest({f.name: p.sha(f) for f in files})


def discover(root):
    """Walk one explicitly chosen input tree. Never silently ignore read errors."""
    require(
        root.name in (RAW, "downscaled") and root.is_dir(), "Choose a curated or downscaled root"
    )

    def fail(error):
        raise error

    skipped = 0
    for folder, dirs, names in os.walk(root, onerror=fail):
        dirs[:] = sorted(
            d
            for d in dirs
            if not d.startswith(".")
            and d not in ("legacy_downscaled_rcp85", "cesm_f09_g16", "rcp85", "zooc")
        )
        for name in dirs:
            require(not (Path(folder) / name).is_symlink(), "Unexpected directory link")
        for name in sorted(names):
            if name.startswith(".") or not name.endswith(".nc"):
                continue
            path = Path(folder) / name
            require(not path.is_symlink(), f"Unexpected link {path}")
            meta = product(path.relative_to(root), root.name == "downscaled")
            if (
                root.is_relative_to(p.SB5)
                and meta["variable"] == "o2"
                and meta["scenario"] != "baseline"
            ):
                # Never treat old SB5 projections as evidence of corrected oxygen.
                skipped += 1
                continue
            yield dict(meta, source=str(path))
    if skipped:
        print(f"[SKIP ] {skipped} future SB5 oxygen files. Select --published-o2 separately.")


def inventory(args):
    items = {}
    sources = (
        published(args.published_o2)
        if args.published_o2
        else discover(args.input.resolve(strict=True))
    )
    for item in sources:
        if args.variables and item["variable"] not in args.variables:
            continue
        if args.scenario and args.scenario != item["scenario"]:
            continue
        if args.period and args.period != (item["period"] or "whole"):
            continue
        key = identity(item)
        require(key not in items, f"Ambiguous source {key}")
        items[key] = item
    require(items, "No inputs selected. Use --published-o2 for future SB5 oxygen.")
    return items


def check_source(item):
    path = Path(item["source"])
    require(path.resolve(strict=True) == path, f"Changed source path {path}")
    digest = p.sha(path)
    require(digest == item.get("expected", digest), f"Changed published source {path}")
    if "mask" in item:
        require(p.sha(local_path(p.SB5, item["mask"])) == item["mask_sha256"], "Wet mask changed")
    return digest


def local_path(root, name):
    path = root / name
    require(
        not Path(name).is_absolute() and ".." not in Path(name).parts and path.resolve() == path,
        f"Unsafe delivery path {name}",
    )
    return path


def valid(tree, outputs):
    try:
        return bool(outputs) and all(
            p.sha(local_path(tree, name)) == digest for name, digest in outputs.items()
        )
    except FileNotFoundError:
        return False


def prepare(workspace, item, version):
    """One immutable candidate per source. Failed attempts never become checkpoints."""
    source = Path(item["source"])
    digest = check_source(item)
    key = cp.digest([version, item, digest])
    checkpoint = workspace / "checkpoints" / (key + ".json")
    if os.path.lexists(checkpoint):
        saved = cp.load(checkpoint)
        tree = local_path(workspace / "objects", saved["object"])
        require(saved["key"] == key and saved["item"] == item, "Wrong checkpoint")
        if valid(tree, saved["outputs"]):
            return saved, "REUSE"
    obj = Path(tempfile.mkdtemp(dir=workspace / "objects", prefix=key[:12] + "-"))
    tree = obj / "tree"
    raw = tree / RAW / item["relative"]
    raw.parent.mkdir(parents=True)
    shutil.copy2(source, raw)
    require(p.sha(raw) == digest, "Failed to copy source")
    if "mask" in item:
        target = local_path(tree, item["mask"])
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(local_path(p.SB5, item["mask"]), target)
        require(p.sha(target) == item["mask_sha256"], "Wet mask copy failed")
    build(tree, obj / "logs", item)
    outputs = {str(f.relative_to(tree)): p.sha(f) for f in sorted(tree.rglob("*")) if f.is_file()}
    require(
        outputs[str(raw.relative_to(tree))] == digest and check_source(item) == digest,
        "Source changed during export",
    )
    saved = dict(
        key=key,
        item=item,
        sha256=digest,
        object=str(tree.relative_to(workspace / "objects")),
        outputs=outputs,
    )
    for name in outputs:
        (tree / name).chmod(0o400)
    cp.save(checkpoint, saved)
    return saved, "BUILT"


# ==============================================================================
# Immutable private releases and complete manifests
# ==============================================================================


def current(workspace):
    link = workspace / "current"
    if not os.path.lexists(link):
        return None, {}
    require(
        link.is_symlink() and link.resolve(strict=True).parent == workspace / "releases",
        "Unexpected catalogue pointer",
    )
    root = link.resolve(strict=True)
    catalogue = cp.load(root / "catalogue.json")
    # A partial refresh must never carry archived products into the new release.
    require(
        all(r["item"]["families"] == ["depths"] for r in catalogue["entries"].values()),
        "Mixed catalogue. Keep this release frozen and choose a new private workspace.",
    )
    return root, catalogue


def rebase(value, tree, release):
    """Remove worker-specific paths from published CSVs and sidecars."""
    if value.startswith(str(tree) + os.sep):
        return str(release / Path(value).relative_to(tree))
    return value


def collect(tree, release, outputs, tables):
    for name in outputs:
        src = local_path(tree, name)
        dst = local_path(release, name)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if name.endswith("_manifest.csv"):
            with src.open(newline="") as stream:
                reader = csv.DictReader(stream)
                header, rows = tables.setdefault(dst, (reader.fieldnames, {}))
                require(header == reader.fieldnames, "Manifest schema mismatch")
                for row in reader:
                    row = {k: rebase(v, tree, release) for k, v in row.items()}
                    key = row.get("staged_relative_path") or row["relative_path"]
                    require(key and key not in rows, f"Duplicate manifest row {key}")
                    rows[key] = row
        elif name.endswith(".provenance.json"):
            data = json.loads(src.read_text())
            data["source"]["path"] = rebase(data["source"]["path"], tree, release)
            data["output"] = rebase(data["output"], tree, release)
            c.write_json(dst, data)
        else:
            # Objects and releases are private and read-only to consumers.
            # A hard link avoids making another full copy of every raster.
            os.link(src, dst)


def manifests(release, tables):
    hashes = {}
    for dst, (fields, rows) in tables.items():
        root = dst.parent
        if root.name == "manifests":
            root = root.parent
            if dst.name != "geotiff_manifest.csv":
                root = root / dst.name.split("_")[0]
        rasters = set(root.rglob("*.tif"))
        indexed = {Path(r.get("staged_file") or r["geotiff_file"]) for r in rows.values()}
        require(
            rasters and rasters == indexed and len(indexed) == len(rows),
            f"Incomplete manifest {dst}",
        )
        with dst.open("x", newline="") as stream:
            writer = csv.DictWriter(stream, fields)
            writer.writeheader()
            for key in sorted(rows):
                writer.writerow(rows[key])
        hashes[str(dst.relative_to(release))] = p.sha(dst)
    require(hashes, "Missing manifests")
    return hashes


def finish(workspace, old, records, selected, version):
    """A filtered update carries unrelated verified entries into the next release."""
    previous, index = old
    combined = {**index.get("entries", {}), **records}
    for key, rec in combined.items():
        require(key == identity(rec["item"]), "Invalid catalogue entry")
        tree = local_path(workspace / "objects", rec["object"])
        require(valid(tree, rec["outputs"]), f"Damaged entry {key}")
    unchanged = (
        previous
        and combined == index["entries"]
        and valid(previous, index["metadata"])
        and all(
            (previous / name).is_file()
            and not (previous / name).is_symlink()
            and (previous / name).samefile(workspace / "objects" / rec["object"] / name)
            for rec in combined.values()
            for name in rec["outputs"]
            if not name.endswith((".csv", ".json"))
        )
    )
    if not unchanged:
        release = Path(tempfile.mkdtemp(dir=workspace / "releases", prefix="release-"))
        tables = {}
        for key, rec in sorted(combined.items()):
            collect(
                local_path(workspace / "objects", rec["object"]), release, rec["outputs"], tables
            )
        metadata = manifests(release, tables)
        for path in release.rglob("*.provenance.json"):
            metadata[str(path.relative_to(release))] = p.sha(path)
        cp.save(release / "catalogue.json", dict(entries=combined, metadata=metadata))
    require(recipe() == version, "Delivery code changed during the run")
    groups = {item["group"] for item in selected.values() if "group" in item}
    if groups:
        verified = {identity(item): item for item in published(",".join(map(str, sorted(groups))))}
        require(
            all(verified.get(k) == item for k, item in selected.items() if "group" in item),
            "Published oxygen inventory changed",
        )
    for key, item in selected.items():
        require(check_source(item) == records[key]["sha256"], "Source changed before release")
    require(current(workspace) == old, "Catalogue changed during delivery")
    if not unchanged:
        link = workspace / ("next-" + uuid.uuid4().hex)
        link.symlink_to(release.relative_to(workspace))
        os.replace(link, workspace / "current")


# ==============================================================================
# Bounded execution and progress
# ==============================================================================


def execute(workspace, items, slots):
    require(items and slots in (1, 2), "Select inputs and choose one or two slots")
    if "SLURM_JOB_ID" in os.environ:
        require(slots <= int(os.environ.get("SLURM_CPUS_PER_TASK", "1")), "Insufficient task CPUs")
    require(
        not workspace.is_relative_to(p.SB5) and workspace.resolve() == workspace,
        "Use a dedicated private workspace outside SB5",
    )
    require(
        all(not Path(x["source"]).is_relative_to(workspace) for x in items.values()),
        "Keep inputs outside the workspace",
    )
    if workspace.exists() and not (workspace / "delivery-root.json").exists():
        require(not any(workspace.iterdir()), "Choose an empty directory")
    cp.private_dir(workspace)
    with cp.exclusive(workspace):
        marker = workspace / "delivery-root.json"
        if not marker.exists():
            cp.save(marker, {"workspace": str(workspace)})
        require(cp.load(marker) == {"workspace": str(workspace)}, "Unexpected workspace")
        for d in ("checkpoints", "objects", "releases"):
            cp.private_dir(workspace / d)
        old = current(workspace)
        version = recipe()
        records = {}
        progress = dict(status="running", total=len(items), built=0, reused=0, slots=slots)
        state = workspace / "progress.json"
        cp.save(state, progress)
        try:
            with ProcessPoolExecutor(
                max_workers=slots, mp_context=multiprocessing.get_context("spawn")
            ) as pool:
                todo = iter(items.items())
                jobs = {}
                while True:
                    while len(jobs) < slots:
                        pair = next(todo, None)
                        if not pair:
                            break
                        key, item = pair
                        jobs[pool.submit(prepare, workspace, item, version)] = key
                    progress["active"] = list(jobs.values())
                    cp.save(state, progress)
                    if not jobs:
                        break
                    for future in wait(jobs, return_when=FIRST_COMPLETED).done:
                        key = jobs.pop(future)
                        records[key], action = future.result()
                        progress["built" if action == "BUILT" else "reused"] += 1
                        print(f"[{action}] {key}", flush=True)
            progress["status"] = "validating"
            cp.save(state, progress)
            finish(workspace, old, records, items, version)
            progress["status"] = "complete"
            cp.save(state, progress)
            print("[READY]", workspace / "current")
        except BaseException as exc:
            progress.update(status="failed", error=str(exc))
            cp.save(state, progress)
            raise


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = cli.add_subparsers(dest="action", required=True)
    sub.add_parser("status").add_argument("workspace", type=Path)
    for command in ("plan", "run"):
        parser = sub.add_parser(command, allow_abbrev=False)
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--input", type=Path)
        group.add_argument("--published-o2", help="Published group indices, for example 8 or 0-152")
        parser.add_argument("--variables", nargs="+", choices=c.VARIABLES)
        parser.add_argument("--scenario", choices=(*b.SCENARIOS, "baseline"))
        parser.add_argument("--period", choices=[t or "whole" for t in b.PERIODS])
        if command == "run":
            parser.add_argument("--workspace", type=Path, required=True)
            parser.add_argument("--slots", type=int, choices=(1, 2), default=1)
    args = cli.parse_args()
    if args.action == "status":
        print(json.dumps(cp.load(args.workspace / "progress.json"), indent=2))
        return
    items = inventory(args)
    if args.action == "plan":
        for item in items.values():
            print(
                item["relative"],
                ",".join(item["families"]),
                "COG" if item["viewer"] else "-",
                sep="\t",
            )
        print("[PLAN]", len(items), "sources")
    else:
        target = args.workspace.resolve()
        if args.input:
            require(
                not target.is_relative_to(args.input.resolve()),
                "Keep delivery outside the input tree",
            )
        execute(target, items, args.slots)


if __name__ == "__main__":
    os.umask(0o077)
    os.environ["GDAL_PAM_ENABLED"] = "NO"
    main()
