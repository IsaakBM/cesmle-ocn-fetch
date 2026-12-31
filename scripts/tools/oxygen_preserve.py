#!/usr/bin/env python3
# ==============================================================================
#  Preserve the validated group 8 workspace without invoking oxygen recovery
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  Live CLI requires private site settings as described in docs/oxygen_restore.md.
#  No guarantees of correctness. Separate live authorization is required.
#
#  python3 -IB scripts/tools/oxygen_preserve.py --help
#  After approval, the first metadata-only batch would use
#  python3 -IB scripts/tools/oxygen_preserve.py --start --accept-unknown-quota
#  For a reviewed continuation, use the printed attempt ID and manifest digest
#  python3 -IB scripts/tools/oxygen_preserve.py --resume "$ID" \
#      --manifest-sha256 "$SHA" --through-batch 2 --accept-unknown-quota
#
#  Reads the original scratch tree and home records. Writes only an exclusive
#  private attempt under SB5 archive. Retain the printed ID and SHA-256 outside
#  SB5 for explicit continuation. Batches 1–4 deliberately leave no completion
#  marker. Check both the final COMPLETE message and a successful exit.
#  Import has no side effects.
#  A nonzero exit requires review. Never treat a partial tree as a complete copy.
# ==============================================================================

"""Copy one batch at a time. Preserve historical identities as evidence only."""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import stat
import struct
import sys


# ==============================================================================
#  1. Define the reviewed source, destination and incremental storage limits
# ==============================================================================

# Only the CLI loads site identities. Offline fixtures supply their own.
SITE_SHA256 = "ee2f5d75a3a604588e6c2b6bea7d2e53f540a0c7a57555d2c9f36edec8293218"
WORK = STATE = ARCHIVE = None
ARCHIVE_INODE = WORK_INODE = LOG_DIR = None
REFERENCE = "9a7f8d093eaf885b082ade3ba32d5d6ab152feb0045a17671053f9b9151a94b0"
PINS = {
    "intent.json": "f5290ba72a847b2b300e8ec650e1695c280509b60d5b707afc0c360b43d028df",
    "workspace.json": "dff6a650283344b2d22aa74b9ec85ba4a7653ce96250b227ac805a5515930d8a",
    "validated.json": "c356c82c9eeefb8f6575fbb87d5011a1204b920ec03c77b6081be6ea2c6e38a9",
}
MODELS = ("CNRM-ESM2-1", "IPSL-CM6A-LR", "MPI-ESM1-2-HR", "MPI-ESM1-2-LR", "UKESM1-0-LL")
GRIDS = {"fine": "0p05", "coarse": "0p25"}
MIB = 1024**2
GIB = 1024**3
BUDGET = 100 * GIB
RESERVE = 1024 * GIB
BLOCK = 8 * MIB
CACHE_WINDOW = 32 * MIB
MEMORY_RESERVE = 256 * MIB
CGROUP_FILE = Path("/proc/self/cgroup")
CGROUP_ROOT = Path("/sys/fs/cgroup")
LIMITS = (100 * MIB, GIB, 5 * GIB)
SOURCE_BYTES = 72538467603
BATCH_COUNTS = [53, 7, 23, 11, 2]
READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
NOATIME = getattr(os, "O_NOATIME", 0)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load_site():
    """Load the original reviewed identities from an owner-only file outside Git."""
    global WORK, STATE, ARCHIVE, ARCHIVE_INODE, WORK_INODE, LOG_DIR
    default = Path(__file__).resolve().parent / ".oxygen-group8.local.json"
    path = Path(os.environ.get("OXYGEN_GROUP8_SITE", default))
    with os.fdopen(os.open(path, READ), "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600,
                "Expected a private Group 8 settings file with mode 0600")
        data = stream.read(8192)
    require(sha(data) == SITE_SHA256, "Group 8 site settings differ from the reviewed record")
    site = json.loads(data)
    WORK, STATE, ARCHIVE = (Path(site[key]) for key in ("work", "state", "archive"))
    ARCHIVE_INODE = site["archive_parent_inode"]
    WORK_INODE = site["work_inode"]
    LOG_DIR = site["log_dir"]
    return site


def available(size):
    usage = os.statvfs(ARCHIVE)
    require(not usage.f_flag & os.ST_RDONLY, "Read-only archive")
    require(usage.f_bavail * usage.f_frsize >= RESERVE + size, "SB5 space reserve reached")
    require(usage.f_favail >= 256, "Low or unavailable inode headroom")


def batch(name, size):
    if not name.endswith(".nc"):
        return 1
    return 2 + sum(size > threshold for threshold in LIMITS)


# ==============================================================================
#  2. Verify the source tree and receipt chain without loading any worker
# ==============================================================================

def stamp(s):
    # Device numbers vary by node. Preserve the remaining P1 identity fields.
    return [s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_mode, s.st_uid, s.st_gid]


def scan():
    files, folders = {}, {}
    for label, base in (("workspace", WORK), ("recovery-state", STATE)):
        require(base.resolve(strict=True) == base and stat.S_IMODE(base.stat().st_mode) == 0o700,
                f"Unsafe root {base}")
        todo = [(label, base)]
        while todo:
            name, path = todo.pop()
            s = path.lstat()
            require(s.st_uid == os.getuid() and s.st_dev == base.stat().st_dev
                    and path.resolve(strict=True) == path, f"Unexpected source {name}")
            if stat.S_ISDIR(s.st_mode):
                folders[name] = stamp(s)
                fd = os.open(path, READ | os.O_DIRECTORY | NOATIME)
                try:
                    for child in os.listdir(fd):
                        require(child not in (".", "..") and not child.endswith(".part"),
                                "Reserved source name")
                        todo.append((name + "/" + child, path / child))
                finally:
                    os.close(fd)
                continue
            require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1, f"Link or special file {name}")
            if path == STATE / "pilot.lock":
                require(s.st_size == 0, "Unexpected operational lock contents")
                continue
            require(s.st_size > 0 and os.access(path, os.R_OK), f"Unreadable or empty {name}")
            files[name] = stamp(s)
    return files, folders


def source_path(name):
    label, relative = name.split("/", 1)
    return {"workspace": WORK, "recovery-state": STATE}[label] / relative


@contextmanager
def source(name, expected):
    path = source_path(name)
    require(path.resolve(strict=True) == path, f"Redirected source {name}")
    with os.fdopen(os.open(path, READ | NOATIME), "rb") as stream:
        before = os.fstat(stream.fileno())
        require(stamp(before) == expected and before.st_nlink == 1, f"Changed source {name}")
        yield stream
        require(stamp(os.fstat(stream.fileno())) == stamp(path.lstat()) == expected,
                f"Source changed during read {name}")


def inventory():
    files, folders = scan()
    require(len(folders) == 63 and folders["workspace"][0] == WORK_INODE,
            "Workspace identity or directory count changed")
    require(sum(s[1] for s in files.values()) == SOURCE_BYTES, "P1 byte total changed")
    require([sum(batch(n, s[1]) == i for n, s in files.items()) for i in range(1, 6)]
            == BATCH_COUNTS, "P1 batch counts changed")
    require(sum(name.endswith(".log") for name in files) == 22
            and sum(name.endswith(".nc") for name in files) == 43, "Changed inventory")
    hashes, records = {}, {}
    for name, attributes in files.items():
        if name.endswith(".nc"):
            continue
        require(attributes[1] <= MIB, f"Unexpected metadata size {name}")
        with source(name, attributes) as stream:
            raw = stream.read(MIB + 1)
        require(len(raw) == attributes[1], "Short metadata read")
        hashes[name] = sha(raw)
        if name == "workspace/.ready":
            continue
        if name.startswith(f"recovery-state/{LOG_DIR}/") and name.endswith(".log"):
            continue
        require(name.endswith(".json"), f"Unexpected file {name}")
        envelope = json.loads(raw)
        require(sha(encode(envelope["record"])) == envelope["sha256"], f"Bad receipt {name}")
        records[name] = envelope["record"]

    def pinned(name):
        key = "recovery-state/" + name
        require(hashes[key] == PINS[name], f"Changed {name}")
        return records.pop(key)

    intent, pointer, validation = map(pinned, ("intent.json", "workspace.json", "validated.json"))
    require(pointer["path"] == str(WORK) and pointer["inode"] == WORK_INODE
            and pointer["context"] == intent["context"]
            and sha(pointer["token"].encode()) == hashes["workspace/.ready"],
            "Original workspace pointer mismatch")
    require(validation["job"] == "1368228" and validation["code"] == REFERENCE
            and validation["group"] == ["ssp585", "2090-2100", ""], "Wrong validation")

    def receipt(parent, stage, keys, context=None):
        record = records.pop(f"workspace/{parent}/{stage}.json")
        require(set(record["outputs"]) == set(keys), f"Unexpected outputs {parent}/{stage}")
        if context is not None:
            require(record["context"] == sha(encode(context)), f"Broken chain {parent}/{stage}")
        outputs = {}
        for key, (filename, fingerprint) in record["outputs"].items():
            saved, checksum = fingerprint
            name = f"workspace/{parent}/{key}/{filename}"
            require(Path(filename).name == filename and filename.endswith(".nc")
                    and name not in hashes and files[name][:4] == saved[1:]
                    and re.fullmatch("[0-9a-f]{64}", checksum), f"Bad fingerprint {name}")
            hashes[name] = checksum
            outputs[key] = fingerprint
        return record, outputs

    targets, members = {}, {}
    for model in MODELS:
        previous, raw = None, {}
        for stage, keys in (("delta", ("native", "quarter")), ("addition", ("fine",)),
                            ("remap", ("raw",)), ("restore", ("coarse",))):
            previous, outputs = receipt(model, stage, keys, previous)
            raw.update(outputs)
        _, released = receipt(model + "/release", "provenance", GRIDS,
                              [intent["context"], model, raw])
        for key in ("native", "quarter"):
            targets[model + "/" + key] = raw[key][1]
        for key, grid in GRIDS.items():
            members[model, grid] = released[key]
            targets[model + "/" + key] = targets[model + "/" + grid] = released[key][1]
    for grid in GRIDS.values():
        stamps = {model: members[model, grid] for model in MODELS}
        _, outputs = receipt(grid, "ensemble", ("model_count", "model_mean", "model_sd", "wet"),
                             [intent["context"], grid, stamps])
        targets.update({grid + "/" + key: value[1] for key, value in outputs.items()})
    require(not records and hashes.keys() == files.keys() and targets == validation["outputs"],
            "Unexpected files or changed validated outputs")
    return dict(files=files, folders=folders, sha256=hashes)


# ==============================================================================
#  3. Confine writes to one private archive attempt and check inherited rights
# ==============================================================================

def check_acl(fd):
    """NFSv4 may inherit named entries even with restrictive Unix modes."""
    raw = os.getxattr(fd, "system.nfs4_acl")
    count, = struct.unpack_from(">I", raw)
    pos = 4
    for _ in range(count):
        kind, flags, mask, length = struct.unpack_from(">IIII", raw, pos)
        pos += 16
        principal = raw[pos:pos + length]
        pos += (length + 3) & ~3
        require(kind == 0, "Unreviewed NFSv4 ACL")
        if not flags & 8 and principal != b"OWNER@":
            require(mask & ~0x120080 == 0, "Non-owner data or management rights")
    require(count and pos == len(raw), "Unreadable NFSv4 ACL")


def private(fd, directory=False):
    s = os.fstat(fd)
    require(s.st_uid == os.getuid() and stat.S_IMODE(s.st_mode) == (0o700 if directory else 0o600)
            and (stat.S_ISDIR if directory else stat.S_ISREG)(s.st_mode), "Unsafe archive entry")
    check_acl(fd)
    return s


def sync_folder(path):
    fd = os.open(path, READ | os.O_DIRECTORY)
    try:
        private(fd, True)
        os.fsync(fd)
    finally:
        os.close(fd)


def check_site():
    require(ARCHIVE.resolve(strict=True) == ARCHIVE and ARCHIVE.stat().st_ino == ARCHIVE_INODE
            and ARCHIVE.stat().st_uid == os.getuid() and ARCHIVE.stat().st_dev == ARCHIVE.parent.stat().st_dev
            and ARCHIVE.stat().st_dev not in (WORK.stat().st_dev, STATE.stat().st_dev),
            "Unexpected archive location or filesystem")
    for path in (WORK, STATE):
        require(path != ARCHIVE and path not in ARCHIVE.parents and ARCHIVE not in path.parents,
                "Source and destination overlap")


@contextmanager
def attempt(token):
    require(re.fullmatch("[0-9a-f]{32}", token), "Invalid attempt ID")
    root = ARCHIVE / ("oxygen-preservation-1368228-" + token)
    old = os.open(".", READ | os.O_DIRECTORY)
    try:
        yield root
    finally:
        os.fchdir(old)
        os.close(old)


def anchor(root, new):
    # Keep relative writes anchored in the private directory even if the shared
    # parent is renamed. Recheck its public name before accepting completion.

    if new:
        root.mkdir(mode=0o700)
    fd = os.open(root, READ | os.O_DIRECTORY)
    try:
        s = private(fd, True)
        require(s.st_dev == ARCHIVE.stat().st_dev and s.st_ino == root.lstat().st_ino,
                "Archive directory changed")
        os.fchdir(fd)
        require(Path.cwd() == root, "Unexpected destination")
        return s.st_ino
    finally:
        os.close(fd)


def layout(plan, ordered):
    """Allow a verified prefix, one pending file and an optional link cleanup."""
    files = set()
    todo = [Path(".")]
    while todo:
        folder = todo.pop()
        for path in folder.iterdir():
            s = path.lstat()
            require(s.st_dev == os.stat(".").st_dev, "Nested mount")
            if stat.S_ISDIR(s.st_mode):
                require(str(path) in plan["folders"], f"Unexpected directory {path}")
                fd = os.open(path, READ | os.O_DIRECTORY)
                try:
                    private(fd, True)
                finally:
                    os.close(fd)
                todo.append(path)
            else:
                require(stat.S_ISREG(s.st_mode), f"Link or special file {path}")
                files.add(str(path))
    files.remove("manifest.json")
    files.remove(".archive.lock")
    done = 0
    for name in [*ordered, "COMPLETE.json"]:
        if name not in files:
            files.discard(name + ".part")
            break
        files.remove(name)
        done += 1
        if name + ".part" in files:
            require(os.path.samefile(name, name + ".part"), "Conflicting partial")
            files.remove(name + ".part")
            break
    require(not files, "Unexpected, conflicting or out-of-order archive files")
    return done


def check_memory():
    """Check the enclosing cgroup v2 limits, including the Slurm allocation."""
    require(hasattr(os, "posix_fadvise") and hasattr(os, "POSIX_FADV_DONTNEED"),
            "Cache release unavailable")
    groups = [line[3:] for line in CGROUP_FILE.read_text().splitlines() if line.startswith("0::/")]
    require(len(groups) == 1 and ".." not in Path(groups[0]).parts, "Expected GRIT cgroup v2")
    group = CGROUP_ROOT / groups[0].lstrip("/")
    bounded = False
    while group != CGROUP_ROOT:
        limit = (group / "memory.max").read_text().strip()
        if limit != "max":
            used = int((group / "memory.current").read_text())
            require(int(limit) - used >= MEMORY_RESERVE,
                    f"Low memory headroom including filesystem cache in {group}")
            bounded = True
        group = group.parent
    require(bounded, "No finite GRIT memory limit found")


def stream_sha256(stream, size, dest=None, prefix=0):
    """Hash in bounded windows, optionally matching a partial and appending its suffix."""
    value = hashlib.sha256()
    offset = 0
    for start in range(0, size, CACHE_WINDOW):
        end = min(start + CACHE_WINDOW, size)
        if size >= CACHE_WINDOW:
            check_memory()
        while offset < end:
            stop = min(end, prefix) if offset < prefix else end
            chunk = stream.read(min(BLOCK, stop - offset))
            require(chunk, "Short read during preservation")
            if offset < prefix:
                require(dest.read(len(chunk)) == chunk, f"Partial prefix mismatch at byte {offset}")
            elif dest is not None:
                require(dest.write(chunk) == len(chunk), "Short archive write")
            value.update(chunk)
            offset += len(chunk)

        # Dirty NFS pages count toward the session limit. Sync before requesting
        # eviction. Advice is optional to the kernel, so recheck before more I/O.

        if dest is not None:
            dest.flush()
            os.fsync(dest.fileno())
        if size >= CACHE_WINDOW:
            for handle in (stream, dest):
                if handle is not None:
                    os.posix_fadvise(handle.fileno(), start, end - start, os.POSIX_FADV_DONTNEED)
    require(not stream.read(1), "Unexpected bytes beyond recorded size")
    return value.hexdigest()


def checked_file(path, size, expected, links=1):
    with os.fdopen(os.open(path, READ), "rb") as stream:
        before = private(stream.fileno())
        require(before.st_size == size and before.st_nlink == links, f"Size or link mismatch {path}")
        require(stream_sha256(stream, size) == expected and stamp(before) == stamp(path.lstat()),
                f"Archive checksum or identity mismatch {path}")


# ==============================================================================
#  4. Verify partial prefixes, write only missing bytes and finalize exclusively
# ==============================================================================

def append_verified(stream, part, size, expected):
    """Only append to the matching unfinished file in an explicitly resumed attempt."""
    pending = os.path.lexists(part)
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_APPEND
    if not pending:
        flags |= os.O_CREAT | os.O_EXCL
    with os.fdopen(os.open(part, flags, 0o600), "r+b", buffering=0) as dest:
        s = private(dest.fileno())
        require(s.st_nlink == 1 and s.st_size <= size, f"Invalid partial {part}")
        require(stream_sha256(stream, size, dest, s.st_size) == expected,
                f"Source checksum mismatch {part}")
    checked_file(part, size, expected)


def finalize(path, size, expected):
    part = Path(str(path) + ".part")
    if not os.path.lexists(path):
        os.link(part, path, follow_symlinks=False)
        sync_folder(path.parent)
    require(os.path.samefile(part, path) and path.lstat().st_nlink == 2, "Final name collision")
    checked_file(path, size, expected, links=2)
    part.unlink()
    sync_folder(path.parent)


def transfer(name, attributes, expected):
    path = Path(name)
    part = Path(name + ".part")
    size = attributes[1]
    available(0 if os.path.lexists(path) else size)
    with source(name, attributes) as stream:
        if os.path.lexists(path):
            require(stream_sha256(stream, size) == expected, f"Changed original {name}")
            if not os.path.lexists(part):
                checked_file(path, size, expected)
                return
        else:
            append_verified(stream, part, size, expected)
    finalize(path, size, expected)
    available(0)


# ==============================================================================
#  5. Bind each continuation to the exact plan, source identity and attempt
# ==============================================================================

def preserve(through, resume=None, pin=None):
    require(1 <= through <= 5 and (resume is None) == (pin is None), "Check batch and resume pin")
    require(resume is not None or through == 1, "Start at batch 1")
    check_site()
    plan = inventory()
    files = plan["files"]
    ordered = sorted(files, key=lambda n: (batch(n, files[n][1]), files[n][1], n))
    total = sum(s[1] for s in files.values())
    require(total + MIB <= BUDGET, "Archive budget exceeded")
    available(total + MIB)
    token = secrets.token_hex(16) if resume is None else resume
    with attempt(token) as root:
        inode = anchor(root, resume is None)
        manifest = encode(dict(version=1, job="1368228", attempt=token, inode=inode,
                               sources=[str(WORK), str(STATE)], **plan))
        checksum = sha(manifest)
        require(len(manifest) < MIB // 2, "Manifest too large")
        if resume is not None:
            require(pin == checksum, "Wrong attempt, manifest or source identity")
        flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
        if resume is None:
            flags |= os.O_CREAT | os.O_EXCL
        with os.fdopen(os.open(".archive.lock", flags, 0o600), "r+b") as lock:
            lock_info = private(lock.fileno())
            require(lock_info.st_nlink == 1 and lock_info.st_size == 0, "Unexpected archive lock")
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if resume is None:
                with os.fdopen(os.open("manifest.json", flags, 0o600), "wb") as stream:
                    private(stream.fileno())
                    stream.write(manifest)
                    stream.flush()
                    os.fsync(stream.fileno())
                sync_folder(Path("."))
            checked_file(Path("manifest.json"), len(manifest), checksum)
            print("Attempt", token, "manifest SHA-256", checksum, flush=True)
            done = layout(plan, ordered)
            limit = sum(batch(name, files[name][1]) <= through for name in ordered)
            cleanup = done == len(files) + 1 and os.path.lexists("COMPLETE.json.part")
            require(done <= limit or (cleanup and through == 5),
                    "Already complete or beyond selected batch")
            prior = sum(batch(name, files[name][1]) < through for name in ordered)
            require(done >= prior, "Do not skip an unfinished batch")
            for folder in sorted(plan["folders"]):
                path = Path(folder)
                if not os.path.lexists(path):
                    path.mkdir(mode=0o700)
                    sync_folder(path)
                    sync_folder(path.parent)
            for index, name in enumerate(ordered[:limit], 1):
                require(Path.cwd() == root and root.lstat().st_ino == inode, "Attempt moved")
                transfer(name, files[name], plan["sha256"][name])
                print("Verified", index, "of", len(files), name, flush=True)
            require(inventory() == plan, "Source inventory changed")
            require(layout(plan, ordered) == limit + int(cleanup), "Unexpected archive state")
            checked_file(Path("manifest.json"), len(manifest), checksum)
            require(Path.cwd() == root and root.lstat().st_ino == inode, "Attempt moved")
            if limit < len(files):
                print("INCOMPLETE through batch", through)
                return token, checksum

            # A complete marker belongs only to a fully reopened and rehashed archive.

            for name in ordered:
                checked_file(Path(name), files[name][1], plan["sha256"][name])
            require(inventory() == plan, "Source changed before completion")
            require(Path.cwd() == root and root.lstat().st_ino == inode, "Attempt moved")
            require(layout(plan, ordered) == limit + int(cleanup), "Archive changed before completion")
            checked_file(Path("manifest.json"), len(manifest), checksum)
            marker = encode(dict(manifest_sha256=checksum, files=len(files), bytes=total))
            available(len(marker))
            if not cleanup:
                append_verified(io.BytesIO(marker), Path("COMPLETE.json.part"), len(marker), sha(marker))
            finalize(Path("COMPLETE.json"), len(marker), sha(marker))
            print("COMPLETE", root, checksum, flush=True)
            return token, checksum


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--start", action="store_true", help="Create one fresh metadata-only attempt")
    mode.add_argument("--resume", metavar="ID", help="Resume the exact private attempt")
    parser.add_argument("--manifest-sha256")
    parser.add_argument("--through-batch", type=int, choices=range(1, 6), default=1,
                        help="1 metadata, 2 through 100 MiB, 3 through 1 GiB, 4 through 5 GiB, 5 all")
    parser.add_argument("--accept-unknown-quota", action="store_true", required=True,
                        help="Acknowledge that filesystem checks cannot guarantee project quota")
    args = parser.parse_args()
    if args.start and (args.through_batch != 1 or args.manifest_sha256 is not None):
        parser.error("Start at batch 1 without a resume pin")
    if args.resume is not None and not re.fullmatch("[a-f0-9]{64}", args.manifest_sha256 or ""):
        parser.error("Resume requires the original manifest SHA-256")
    site = load_site()
    require(sys.platform == "linux" and pwd.getpwuid(os.getuid()).pw_name == site["account"]
            and NOATIME, "Expected GRIT Linux account")
    os.umask(0o077)
    preserve(args.through_batch, args.resume, args.manifest_sha256)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(f"STOP. Preserve all evidence and review before resuming. {error}")
