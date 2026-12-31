#!/usr/bin/env python3
# ==============================================================================
#  Verify an isolated restoration of the completed group 8 preservation archive
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  Live CLI requires private site settings as described in docs/oxygen_restore.md.
#  No guarantees of correctness. Separate live approval is required.
#
#  python3 -IB scripts/tools/oxygen_restore_verify.py "$RESTORED_ROOT"
#  Requires netCDF4 and NumPy. Reads the pinned archive and an existing private
#  scratch rehearsal. Prints JSON to stdout. No restore, repair or resume path.
# ==============================================================================

"""Verify historical evidence and readable copies without activating checkpoints."""

import argparse
import json
import os
from pathlib import Path
import stat
import sys

import netCDF4 as nc
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oxygen_preserve as p

require = p.require
TOKEN = ARCHIVE = ARCHIVE_INODE = None


def load_site():
    """Use the same private identity record as the preservation command."""
    global TOKEN, ARCHIVE, ARCHIVE_INODE
    site = p.load_site()
    TOKEN = site["attempt"]
    ARCHIVE = p.ARCHIVE / "oxygen-preservation" / ("oxygen-preservation-1368228-" + TOKEN)
    ARCHIVE_INODE = site["archive_inode"]
    return site


MANIFEST = "e24538f7ee113979c3254986bcae527c3e73a4894b2592b26794034234056709"
MARKER = "d885a9f3ee7a0d70e5626ad3c7531b4a3f7fc8fdde161a530d29bedc31addeef"
ARCHIVE_STAMPS = "d32917414b16cd34c06ee1113f4e4ec7bc77e0b31432f6efc9238bfebf1a8ea7"
CONTROLS = {"manifest.json", "COMPLETE.json", ".archive.lock"}
DIMS = ("time", "depth", "lat", "lon")
SHAPES = {key: (1, 50, 180 * r + 1, 360 * r)
          for key, r in dict(native=1, coarse=4, fine=20).items()}


# ==============================================================================
#  1. Confine reads to the two private trees and bind each open to its identity
# ==============================================================================

def identity(s):
    return [s.st_dev, *p.stamp(s)]


def snapshot(root, archive):
    entries = {}
    device = root.lstat().st_dev

    def visit(path):
        s = path.lstat()
        folder = stat.S_ISDIR(s.st_mode)
        require(s.st_dev == device and s.st_uid == os.getuid()
                and stat.S_IMODE(s.st_mode) == (0o700 if folder else 0o600)
                and (folder or (stat.S_ISREG(s.st_mode) and s.st_nlink == 1)),
                f"Unsafe entry {path}")
        require(path.resolve(strict=True) == path, f"Redirected entry {path}")
        fd = os.open(path, p.READ | p.NOATIME | (os.O_DIRECTORY if folder else 0))
        try:
            require(identity(os.fstat(fd)) == identity(s), f"Changed entry {path}")
            if archive:
                p.private(fd, folder)
            entries[str(path.relative_to(root))] = identity(s)
            if folder:
                for name in os.listdir(fd):
                    visit(path / name)
        finally:
            os.close(fd)

    visit(root)
    return entries


def read_verified(root, name, entries, digest, metadata=False):
    path = root / name
    require(path.resolve(strict=True) == path, f"Redirected file {name}")
    with os.fdopen(os.open(path, p.READ | p.NOATIME), "rb") as stream:
        s = os.fstat(stream.fileno())
        require(identity(s) == entries[name] and stat.S_ISREG(s.st_mode) and s.st_nlink == 1,
                f"Changed file {name}")
        if metadata:
            require(s.st_size <= p.MIB, f"Oversized record {name}")
            data = stream.read(p.MIB + 1)
            actual = p.sha(data)
        else:
            data = None
            actual = p.stream_sha256(stream, s.st_size)
        require(actual == digest, f"SHA-256 mismatch {path}")
        require(identity(os.fstat(stream.fileno())) == identity(path.lstat()) == entries[name],
                f"Unstable file {name}")
    return data


def evidence_index(entries):
    require(CONTROLS <= entries.keys() and all(stat.S_ISREG(entries[n][5]) for n in CONTROLS)
            and entries[".archive.lock"][2] == 0,
            "Missing archive controls or unexpected lock contents")
    raw = read_verified(ARCHIVE, "manifest.json", entries, MANIFEST, True)
    marker = read_verified(ARCHIVE, "COMPLETE.json", entries, MARKER, True)
    require(marker == p.encode(dict(manifest_sha256=MANIFEST, files=96, bytes=p.SOURCE_BYTES)),
            "Wrong completion marker")
    plan = json.loads(raw)
    files, folders = plan["files"], plan["folders"]
    require(plan["version"] == 1 and plan["job"] == "1368228" and plan["attempt"] == TOKEN
            and plan["inode"] == entries["."][1] == ARCHIVE_INODE
            and plan["sources"] == [str(p.WORK), str(p.STATE)]
            and folders["workspace"][0] == p.WORK_INODE, "Wrong archive or original identity")
    require(len(files) == 96 and len(folders) == 63 and plan["sha256"].keys() == files.keys()
            and sum(s[1] for s in files.values()) == p.SOURCE_BYTES
            and sum(n.endswith(".nc") for n in files) == 43, "Wrong inventory")
    return plan


# ==============================================================================
#  2. Reconstruct the historical dependency chain against recorded identities
# ==============================================================================

def history(plan, metadata):
    hashes = plan["sha256"]
    records = {}
    for name, data in metadata.items():
        if name.endswith(".json"):
            envelope = json.loads(data)
            record = envelope["record"]
            require(p.sha(p.encode(record)) == envelope["sha256"], f"Receipt hash {name}")
            records[name] = record
    for name, digest in p.PINS.items():
        require(hashes["recovery-state/" + name] == digest, f"Changed historical pin {name}")
    intent, pointer, validation = (records.pop("recovery-state/" + key + ".json")
                                   for key in ("intent", "workspace", "validated"))
    require(pointer["path"] == str(p.WORK) and pointer["inode"] == p.WORK_INODE
            and pointer["context"] == intent["context"]
            and pointer["token"].encode() == metadata["workspace/.ready"], "Historical pointer")
    require(validation["job"] == "1368228" and validation["code"] == p.REFERENCE
            and validation["group"] == ["ssp585", "2090-2100", ""], "Historical validation")
    covered = set()

    def receipt(parent, stage, keys, upstream=None):
        row = records.pop(f"workspace/{parent}/{stage}.json")
        require(set(row["outputs"]) == set(keys), f"Receipt outputs {parent}/{stage}")
        if upstream is not None:
            require(row["context"] == p.sha(p.encode(upstream)), f"Dependency {parent}/{stage}")
        results = {}
        for key, (filename, fingerprint) in row["outputs"].items():
            name = f"workspace/{parent}/{key}/{filename}"
            saved, digest = fingerprint
            require(name not in covered and Path(filename).name == filename
                    and saved[1:] == plan["files"][name][:4] and hashes[name] == digest,
                    f"Historical fingerprint {name}")
            covered.add(name)
            results[key] = fingerprint
        return row, results

    members, targets = {}, {}
    for model in p.MODELS:
        prior, raw = None, {}
        for stage, keys in (("delta", ("native", "quarter")), ("addition", ("fine",)),
                            ("remap", ("raw",)), ("restore", ("coarse",))):
            prior, outputs = receipt(model, stage, keys, prior)
            raw.update(outputs)
        _, released = receipt(model + "/release", "provenance", p.GRIDS,
                              [intent["context"], model, raw])
        for key in ("native", "quarter"):
            targets[model + "/" + key] = raw[key][1]
        for key, grid in p.GRIDS.items():
            members[model, grid] = released[key]
            targets[model + "/" + grid] = targets[model + "/" + key] = released[key][1]
    for grid in p.GRIDS.values():
        dependencies = {model: members[model, grid] for model in p.MODELS}
        _, outputs = receipt(grid, "ensemble", ("model_count", "model_mean", "model_sd", "wet"),
                             [intent["context"], grid, dependencies])
        targets.update({grid + "/" + key: fp[1] for key, fp in outputs.items()})
    require(not records and covered == {n for n in hashes if n.endswith(".nc")}
            and len(targets) == 38 and targets == validation["outputs"], "Incomplete validation chain")


# ==============================================================================
#  3. Reopen restored NetCDF data and decode every depth in bounded row slices
# ==============================================================================

def readable(path):
    stage = path.parent.name
    grid = path.parent.parent.name
    resolution = "fine" if stage == "fine" or grid == "0p05" else "coarse"
    shape = SHAPES["native" if stage == "native" else resolution]
    wet = stage == "wet"
    dims = DIMS[1:] if wet else DIMS
    delta = stage in ("native", "quarter")
    main = stage if stage in ("wet", "model_count") else "o2"
    fields = [main]
    if stage in ("native", "quarter", "fine", "raw", "coarse"):
        fields.append("o2_model_historical" if delta else "o2_fractional_applied")

    large = path.lstat().st_size >= p.CACHE_WINDOW
    if large:
        p.check_memory()
    with nc.Dataset(path, "r") as ds:
        require(not ds.groups and set(fields) <= ds.variables.keys(), f"Missing field {path}")
        for key in fields:
            var = ds[key]
            require(var.dimensions == dims and var.shape == (shape[1:] if wet else shape)
                    and var.dtype.kind in "iuf", f"Unexpected field {path} {key}")
            var.set_var_chunk_cache(size=8 * p.MIB)
        if not wet:
            units = "1" if main == "model_count" else ("mol m-3" if delta else "mmol m-3")
            require(getattr(ds[main], "units", None) == units, f"Unexpected units {path}")
        for axis in DIMS[1:]:
            coord = ds[axis][:]
            require(ds[axis].dimensions == (axis,) and not np.ma.is_masked(coord)
                    and np.isfinite(coord).all(), f"Unreadable axis {path} {axis}")
        for key, var in ds.variables.items():
            if key not in fields and key not in DIMS[1:]:
                require(var.size <= p.MIB, f"Unexpected ancillary array {key}")
                var[...]
        for depth in range(shape[1]):
            if large:
                p.check_memory()
            for row in range(0, shape[2], 64):
                ix = (depth, slice(row, row + 64), slice(None))
                if not wet:
                    ix = (0, *ix)
                values = [np.ma.asarray(ds[key][ix], dtype=float).filled(np.nan) for key in fields]
                require(all(not np.isinf(v).any() for v in values), f"Infinite data {path} {depth}")
                x = values[0]
                if wet:
                    require(np.all((x == 0) | (x == 1)), f"Invalid wet mask {path} {depth}")
                elif main == "model_count":
                    require(np.isin(x, range(6)).all(), f"Invalid count {path} {depth}")
                if len(values) == 2:
                    y = values[1]
                    require(np.array_equal(np.isnan(x), np.isnan(y)), f"Unpaired fields {path} {depth}")
                    if not delta and stage != "raw":
                        require(np.all(np.isnan(y) | (y == 0) | (y == 1)), f"Invalid flag {path} {depth}")
                if main == "o2":
                    oxygen = values[1] if delta else x
                    require(not (oxygen < 0).any(), f"Negative oxygen {path} {depth}")


# ==============================================================================
#  4. Report a content-only result and reject historical identity reuse
# ==============================================================================

def verify(restored):
    require(restored.parent == p.WORK.parent and restored.name.startswith(".oxygen-restore-")
            and restored.resolve(strict=True) == restored and ARCHIVE.resolve(strict=True) == ARCHIVE,
            "Expected separate private rehearsal and archive paths")
    archive = snapshot(ARCHIVE, True)
    plan = evidence_index(archive)
    copy = snapshot(restored, False)
    files, folders = plan["files"], plan["folders"]
    expected = set(files) | set(folders) | {"."}
    require(set(archive) == expected | CONTROLS and set(copy) == expected, "Unexpected tree contents")
    for entries in (archive, copy):
        require(all(stat.S_ISDIR(entries[n][5]) for n in folders)
                and all(stat.S_ISREG(entries[n][5]) for n in files), "Wrong entry type")
    require(p.sha(p.encode({n: archive[n][1:] for n in files})) == ARCHIVE_STAMPS,
            "Changed archive identities")
    require(copy["workspace"][1] != p.WORK_INODE, "Historical workspace identity reused")
    metadata = {}
    for name, saved in files.items():
        require(copy[name][2] == archive[name][2] == saved[1]
                and copy[name][:2] != archive[name][:2], f"File size or identity {name}")
        # Workspace and rehearsal are siblings on scratch. Home state may have
        # coincident inode numbers on another filesystem.

        if name.startswith("workspace/"):
            require(copy[name][1] != saved[0], f"Historical inode reused {name}")
        digest = plan["sha256"][name]
        read_verified(ARCHIVE, name, archive, digest)
        data = read_verified(restored, name, copy, digest, not name.endswith(".nc"))
        if data is not None:
            metadata[name] = data
    history(plan, metadata)
    for name in files:
        if name.endswith(".nc"):
            path = restored / name
            require(path.resolve(strict=True) == path and identity(path.lstat()) == copy[name],
                    f"Changed before decoding {name}")
            readable(path)
    require(snapshot(restored, False) == copy and snapshot(ARCHIVE, True) == archive,
            "Unstable rehearsal or archive")
    return dict(content_verified=True, checkpoint_reuse=False, manifest_sha256=MANIFEST,
                files=len(files), bytes=p.SOURCE_BYTES, netcdf=43, receipts=27, targets=38,
                restored_root=str(restored), restored_identities=copy)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("restored_root", type=Path)
    args = parser.parse_args()
    try:
        load_site()
        print(json.dumps(verify(args.restored_root), sort_keys=True))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, IndexError) as error:
        sys.exit(f"STOP. Preserve the rehearsal for review. {error}")
