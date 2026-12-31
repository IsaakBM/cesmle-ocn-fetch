#!/usr/bin/env python3
# ==============================================================================
#  Observe the first appearance of a sequential diagnostic's SB5 fixture
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Diagnostic use only.
#
#  python3 -IB scripts/tools/test_oxygen_sequential_visibility.py -v
#  This library receives a diagnostic wrapper and a writer job number.
#  It returns the checked handoff record or raises. No submission or writes.
# ==============================================================================

"""Wrap the initial writer confirmation only. Final confirmation stays strict."""

import errno
import json
import os
import stat
import sys
import time


# ==============================================================================
#  1. Authenticate the writer record without looking up any new SB5 child
# ==============================================================================

def writer_record(site, seq, run, job, outcome):
    outcome.confirm(job, run.nonce)
    seq.check_layout(run)
    seq.require(run.nonce == site.TOKEN and tuple(root.parent for root in run.roots) == site.BASES,
                "Unexpected diagnostic parents")
    home = run.roots[0]
    site.checked_directory(home)
    site.nfs_private(home)
    path = home / "writer.json"
    info = path.lstat()
    seq.require(stat.S_IMODE(info.st_mode) == 0o400, "Wrong writer record mode")
    raw = seq.adm.read(path, outcome.digest)
    record = json.loads(raw, object_pairs_hook=seq.adm.unique)
    entries = record["stores"]
    seq.require(set(entries) == set(seq.probe.STORES), "Wrong store inventory")
    for store, entry in entries.items():
        seq.require(set(entry) == {"root_inode", "marker_inode", "sha256"}
                    and all(type(entry[k]) is int and entry[k] > 0 for k in ("root_inode", "marker_inode"))
                    and entry["sha256"] == seq.probe.rec.digest([run.nonce, store]),
                    "Invalid writer inventory")
    expected = dict(nonce=run.nonce, writer=job.number, node=job.node,
                    runtime=sys.version.split()[0], stores=entries)
    seq.require(raw == seq.adm.encode(expected), "Wrong writer record")
    return entries, (info.st_dev, info.st_ino)


def checked_root(site, seq, root, store, entry):
    seq.require(site.checked_directory(root) == entry["root_inode"], "Replaced diagnostic root")
    if store != "scratch":
        site.nfs_private(root)


def check_contents(site, seq, run, entries, stores):
    for root, store in zip(run.roots, seq.probe.STORES):
        if store not in stores:
            continue
        entry = entries[store]
        checked_root(site, seq, root, store, entry)
        expected = {"fixture", "writer.json"} if store == "home" else {"fixture"}
        seq.require({p.name for p in root.iterdir()} == expected, "Unexpected fixture files")
        marker = root / "fixture"
        info = marker.lstat()
        seq.require(info.st_ino == entry["marker_inode"] and stat.S_IMODE(info.st_mode) == 0o400,
                    "Marker identity or permissions changed")
        seq.adm.read(marker, entry["sha256"])


# ==============================================================================
#  2. Only a missing first name below a verified directory may be observed again
# ==============================================================================

LIMIT_NS = 60_000_000_000


def lookup(directory, name):
    return os.stat(name, dir_fd=directory, follow_symlinks=False)


def observe(site, seq, run, entries):
    base = site.BASES[2]
    root = run.roots[2]
    entry = entries["sb5-tmp"]
    initial_base = base.lstat()
    started = time.monotonic_ns()
    deadline = started + LIMIT_NS
    delay = 250_000_000

    def remaining():
        left = deadline - time.monotonic_ns()
        if left <= 0:
            raise TimeoutError("SB5 first appearance deadline reached")
        return left

    def trusted_parent(parent):
        seq.require(site.checked_directory(base) == site.IDS[2]
                    and os.path.samestat(initial_base, base.lstat()), "Changed SB5 parent")
        site.nfs_private(base)
        if parent == root:
            checked_root(site, seq, root, "sb5-tmp", entry)

    for parent, name, identity in ((base, root.name, "root_inode"), (root, "fixture", "marker_inode")):
        while True:
            remaining()
            trusted_parent(parent)
            fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                opened = os.fstat(fd)
                seq.require(os.path.samestat(opened, parent.lstat())
                            and opened.st_dev == initial_base.st_dev
                            and opened.st_ino == (site.IDS[2] if parent == base else entry["root_inode"]),
                            "Parent changed on open")
                remaining()
                try:
                    info = lookup(fd, name)
                except FileNotFoundError as error:
                    if error.errno != errno.ENOENT:
                        raise
                    info = None
                # A positive listing contradicts a failed lookup. Unexpected
                # siblings also invalidate this private, single-use fixture.
                if info is None:
                    seq.require(not os.listdir(fd), "Contradictory or unexpected SB5 listing")
            finally:
                os.close(fd)
            trusted_parent(parent)
            left = remaining()
            if info is not None:
                seq.require(info.st_dev == initial_base.st_dev and info.st_ino == entry[identity],
                            "Unexpected SB5 identity")
                if parent == base:
                    checked_root(site, seq, root, "sb5-tmp", entry)
                else:
                    seq.require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o400
                                and info.st_uid == os.getuid() and info.st_nlink == 1, "Unsafe SB5 marker")
                break
            print(json.dumps(dict(phase="sb5_absent", path=identity, utc_ns=time.time_ns(),
                                  elapsed_ns=LIMIT_NS - left)), file=sys.stderr, flush=True)
            time.sleep(min(delay, remaining()) / 1e9)
            delay = min(2 * delay, 2_000_000_000)
        print(json.dumps(dict(phase="sb5_visible", path=identity, utc_ns=time.time_ns(),
                              elapsed_ns=LIMIT_NS - remaining())), file=sys.stderr, flush=True)
    remaining()


# ==============================================================================
#  3. Repeat all original gates before returning any handoff evidence
# ==============================================================================

def confirm_writer(site, number):
    """Use the sequential site's binding, closure and ACL checks with synthetic inputs offline."""
    seq, run = site.bind()
    writer = seq.Job("A", number)
    first = site.closure(seq, run, writer)
    entries, identity = writer_record(site, seq, run, writer, first)
    check_contents(site, seq, run, entries, ("home", "scratch"))
    observe(site, seq, run, entries)

    # No exception after initial visibility can return to the wait loop.
    rebound, current = site.bind()
    seq.require(rebound is seq and current == run, "Changed diagnostic binding")
    final = site.closure(seq, run, writer)
    seq.require(final == first, "Changed writer outcome")
    seq.require(writer_record(site, seq, run, writer, final) == (entries, identity),
                "Changed writer evidence")
    site.roots_ok(run)
    seq.check_record(run, writer, first.digest)
    run.validate()
    return dict(run=run.nonce, writer=writer.number, exit=first.exit_code,
                rows=first.accounting, active=first.active, digest=first.digest)
