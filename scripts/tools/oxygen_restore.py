#!/usr/bin/env python3
# ==============================================================================
#  Restore one reviewed batch of the private Group 8 archive into isolation
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  Live CLI requires private site settings as described in docs/oxygen_restore.md.
#  No guarantees of correctness. Live operation requires separate approval.
#
#  python3 -IB scripts/tools/oxygen_restore.py --help
#  python3 -IB scripts/tools/oxygen_restore.py --start --accept-unknown-quota
#  python3 -IB scripts/tools/oxygen_restore.py --resume "$ID" --inode "$INO" \
#      --batch 2 --previous-sha256 "$PIN" --accept-unknown-quota
#
#  Reads the fixed SB5 archive. Writes only under a private scratch sibling.
#  Retain the attempt record and each successful JSON report outside both trees.
#  No activation, migration, publication, automatic continuation or cleanup.
# ==============================================================================

"""Restore a single batch and stop for review. Historical pointers are inert."""

import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oxygen_restore_verify as v

p = v.p
require = p.require
SCRATCH_INODE = None
BATCHES = ((53, 535170), (7, 106928512), (23, 12556687280),
           (11, 38929997479), (2, 20944319162))


# ==============================================================================
#  1. Pin the completed source and plan a single incremental batch
# ==============================================================================

def archive_plan():
    require(v.ARCHIVE.resolve(strict=True) == v.ARCHIVE, "Redirected archive")
    source = v.snapshot(v.ARCHIVE, True)
    plan = v.evidence_index(source)
    files, folders = plan["files"], plan["folders"]
    require(set(source) == set(files) | set(folders) | v.CONTROLS | {"."}
            and all(stat.S_ISDIR(source[n][5]) for n in folders), "Unexpected archive layout")
    require(p.sha(p.encode({n: source[n][1:] for n in files})) == v.ARCHIVE_STAMPS,
            "Archive identity changed")
    for name in (*files, *folders):
        parts = Path(name).parts
        require(parts and parts[0] in ("workspace", "recovery-state") and ".." not in parts
                and str(Path(name)) == name and not name.endswith(".part"), "Invalid relative path")
    batches = [[] for _ in BATCHES]
    for name in sorted(files, key=lambda n: (files[n][1], n)):
        size = files[name][1]
        require(stat.S_ISREG(source[name][5]) and source[name][2] == size > 0, f"Bad file {name}")
        batches[p.batch(name, size) - 1].append(name)
    totals = tuple((len(names), sum(files[n][1] for n in names)) for names in batches)
    require(totals == BATCHES and len(batches[0]) == 53
            and set(batches[0]) == {n for n in files if not n.endswith(".nc")}, "Batch mismatch")
    metadata = {n: v.read_verified(v.ARCHIVE, n, source, plan["sha256"][n], True)
                for n in batches[0]}
    v.history(plan, metadata)
    return source, plan, batches


def capacity(parent, needed):
    usage = os.statvfs(parent)
    require(not usage.f_flag & os.ST_RDONLY and usage.f_bavail * usage.f_frsize >= needed + p.RESERVE,
            "Insufficient scratch headroom")
    # BeeGFS reports all inode counters as zero when accounting is unavailable.

    require(usage.f_favail >= 256 or usage.f_files == usage.f_ffree == usage.f_favail == 0,
            "Low scratch inode headroom")


def site(parent):
    s = parent.lstat()
    require(parent.resolve(strict=True) == parent and stat.S_ISDIR(s.st_mode)
            and s.st_uid == os.getuid() and s.st_ino == SCRATCH_INODE
            and s.st_dev != v.ARCHIVE.stat().st_dev, "Unexpected scratch parent or device")
    return s


# ==============================================================================
#  2. Anchor writes and the nonblocking lock in the private rehearsal
# ==============================================================================

def private(s, device, folder):
    require(s.st_dev == device and s.st_uid == os.getuid()
            and stat.S_IMODE(s.st_mode) == (0o700 if folder else 0o600)
            and (stat.S_ISDIR(s.st_mode) if folder else stat.S_ISREG(s.st_mode) and s.st_nlink == 1),
            "Unsafe scratch entry")


@contextmanager
def directory(fd, path, create=False):
    """Descend only from the open root. Never follow a replaced component."""
    device = os.fstat(fd).st_dev
    current = os.dup(fd)
    try:
        for component in path.parts:
            if create:
                try:
                    os.mkdir(component, 0o700, dir_fd=current)
                except FileExistsError:
                    pass
                else:
                    os.fsync(current)
            child = os.open(component, p.READ | os.O_DIRECTORY, dir_fd=current)
            os.close(current)
            current = child
            private(os.fstat(current), device, True)
        yield current
    finally:
        os.close(current)


@contextmanager
def attempt(token, inode):
    parent = p.WORK.parent
    before = site(parent)
    root = parent / (".oxygen-restore-" + token)
    if inode is None:
        root.mkdir(mode=0o700)
    fd = os.open(root, p.READ | os.O_DIRECTORY)
    try:
        s = os.fstat(fd)
        private(s, before.st_dev, True)
        require(inode is None or s.st_ino == inode, "Wrong rehearsal inode")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

        def anchored():
            require(os.path.samestat(before, site(parent)) and os.path.samestat(s, root.lstat()),
                    "Rehearsal moved")
            private(os.fstat(fd), s.st_dev, True)

        anchored()
        if inode is None:
            require(not os.listdir(fd), "Fresh rehearsal is not empty")
        print(json.dumps(dict(attempt=token, inode=s.st_ino, root=str(root))), file=sys.stderr, flush=True)
        yield root, fd, anchored
        anchored()
    finally:
        os.close(fd)


# ==============================================================================
#  3. Match the partial prefix before appending and publish only within scratch
# ==============================================================================

def transfer(fd, name, source, digest, pending, anchored):
    path = Path(name)
    leaf, part = path.name, path.name + ".part"
    length = source[name][2]
    original = v.ARCHIVE / path
    capacity(p.WORK.parent, length)
    anchored()
    require(original.resolve(strict=True) == original, f"Redirected source {name}")
    with directory(fd, path.parent) as folder:
        device = os.fstat(folder).st_dev
        flags = os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
        if pending is None:
            flags |= os.O_CREAT | os.O_EXCL
        with os.fdopen(os.open(original, p.READ | p.NOATIME), "rb") as src:
            require(v.identity(p.private(src.fileno())) == source[name], f"Source changed {name}")
            with os.fdopen(os.open(part, flags, 0o600, dir_fd=folder), "r+b", buffering=0) as dst:
                initial = os.fstat(dst.fileno())
                private(initial, device, False)
                require(initial.st_size <= length and (v.identity(initial) == pending if pending
                        else initial.st_size == 0), f"Unexpected partial {name}")
                require(p.stream_sha256(src, length, dst, initial.st_size) == digest,
                        f"Archive SHA-256 mismatch {name}")
                written = os.fstat(dst.fileno())
                private(written, device, False)
            require(v.identity(os.fstat(src.fileno())) == v.identity(original.lstat()) == source[name],
                    f"Unstable archive file {name}")

        with os.fdopen(os.open(part, p.READ, dir_fd=folder), "rb") as check:
            require(v.identity(os.fstat(check.fileno())) == v.identity(written)
                    and p.stream_sha256(check, length) == digest, f"Partial verification failed {name}")
        anchored()
        require(v.identity(os.stat(part, dir_fd=folder, follow_symlinks=False)) == v.identity(written),
                f"Partial changed {name}")
        os.link(part, leaf, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
        os.fsync(folder)
        for item in (leaf, part):
            s = os.stat(item, dir_fd=folder, follow_symlinks=False)
            require(os.path.samestat(s, written) and s.st_nlink == 2, "Finalization conflict")
        os.unlink(part, dir_fd=folder)
        os.fsync(folder)
        final = os.stat(leaf, dir_fd=folder, follow_symlinks=False)
        private(final, device, False)
        require(os.path.samestat(final, written), "Final identity changed")
    capacity(p.WORK.parent, 0)
    return v.identity(final)


# ==============================================================================
#  4. Accept an exact prefix, with a separate metadata-only stopping point
# ==============================================================================

def acceptance(root, entries, names, batch):
    # Subdirectory times change when adding later batches. Bind their inodes
    # and all closed file stamps. Device IDs may vary between login nodes.

    folders = {n: row[1] for n, row in entries.items() if stat.S_ISDIR(row[5])}
    closed = {n: entries[n][1:] for n in names}
    return p.sha(p.encode(dict(root=str(root), manifest=v.MANIFEST, batch=batch,
                               folders=folders, closed=closed)))


def read_copy(root, entries, plan, name):
    saved = plan["files"][name]
    require(entries[name][2] == saved[1] and stat.S_ISREG(entries[name][5]), f"Bad payload {name}")
    if name.startswith("workspace/"):
        require(entries[name][1] != saved[0], f"Historical inode reused {name}")
    return v.read_verified(root, name, entries, plan["sha256"][name], not name.endswith(".nc"))


def check_payload(root, entries, plan, names):
    metadata = {}
    for n in names:
        raw = read_copy(root, entries, plan, n)
        if raw is not None:
            metadata[n] = raw
    require(len(metadata) == 53, "Missing metadata")
    v.history(plan, metadata)


def restore(batch=1, token=None, inode=None, previous=None):
    require(1 <= batch <= 5 and (token is None) == (inode is None), "Invalid attempt")
    require((batch == 1 and previous is None) or
            (batch > 1 and token and re.fullmatch("[0-9a-f]{64}", previous or "")),
            "Require the preceding batch acceptance digest")
    if token is None:
        token = secrets.token_hex(16)
    require(re.fullmatch("[0-9a-f]{32}", token), "Invalid attempt ID")
    source, plan, batches = archive_plan()
    folders = set(plan["folders"]) | {"."}
    prior = [n for group in batches[:batch - 1] for n in group]
    selected = batches[batch - 1]
    accepted = prior + selected
    capacity(p.WORK.parent, BATCHES[batch - 1][1])
    with attempt(token, inode) as (root, fd, anchored):
        entries = v.snapshot(root, False)
        if batch == 1 and set(entries) <= folders:
            for name in sorted(plan["folders"]):
                with directory(fd, Path(name), create=True):
                    pass
            entries = v.snapshot(root, False)
        require(all(n in entries and stat.S_ISDIR(entries[n][5]) for n in folders)
                and entries["workspace"][1] != p.WORK_INODE, "Missing or unsafe directories")
        done = next((i for i, n in enumerate(selected) if n not in entries), len(selected))
        closed = prior + selected[:done]
        partial = selected[done] + ".part" if done < len(selected) else None
        expected = folders | set(closed)
        require(set(entries) == expected or (partial and set(entries) == expected | {partial}),
                "Unexpected, skipped or incomplete batch")
        if prior:
            require(acceptance(root, entries, prior, batch - 1) == previous, "Wrong preceding digest")
        if closed:
            if len(closed) >= 53:
                check_payload(root, entries, plan, closed)
            else:
                for n in closed:
                    read_copy(root, entries, plan, n)
        for n in selected[done:]:
            entries[n] = transfer(fd, n, source, plan["sha256"][n], entries.get(n + ".part"), anchored)
            anchored()
            read_copy(root, entries, plan, n)
            print("Restored", n, file=sys.stderr, flush=True)

        anchored()
        current = v.snapshot(root, False)
        require(set(current) == folders | set(accepted)
                and all(current[n] == entries[n] for n in accepted)
                and all(current[n][:2] == entries[n][:2] for n in folders), "Rehearsal changed")
        # Recheck the entire metadata chain at each boundary. Scientific files
        # were read back individually above or checked in the resumed prefix.

        check_payload(root, current, plan, batches[0])
        require(v.snapshot(root, False) == current and v.snapshot(v.ARCHIVE, True) == source
                and v.evidence_index(source) == plan, "Unstable restoration or archive")
        result = dict(attempt=token, inode=current["."][1], batch=batch,
                      files=len(accepted), bytes=sum(current[n][2] for n in accepted),
                      metadata_verified=True, checkpoint_reuse=False, content_verified=False,
                      acceptance_sha256=acceptance(root, current, accepted, batch))
        if batch == 5:
            full = v.verify(root)
            require(full["content_verified"] is True and full["checkpoint_reuse"] is False
                    and full["restored_identities"] == current
                    and full["manifest_sha256"] == v.MANIFEST and full["files"] == 96
                    and full["bytes"] == p.SOURCE_BYTES, "Full verification failed")
            result.update(full)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--start", action="store_true")
    action.add_argument("--resume")
    parser.add_argument("--inode", type=int)
    parser.add_argument("--batch", type=int, choices=range(1, 6), default=1)
    parser.add_argument("--previous-sha256")
    parser.add_argument("--accept-unknown-quota", action="store_true", required=True)
    args = parser.parse_args()
    global SCRATCH_INODE
    site = v.load_site()
    SCRATCH_INODE = site["scratch_inode"]
    require(sys.platform == "linux" and p.NOATIME and p.pwd.getpwuid(os.getuid()).pw_name == site["account"],
            "Expected GRIT Linux account")
    os.umask(0o077)
    result = restore(args.batch, args.resume, args.inode, args.previous_sha256)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, IndexError) as error:
        sys.exit(f"STOP. Preserve the attempt for review. {error}")
