#!/usr/bin/env python3
# ==============================================================================
#  Observe synthetic marker stability before the oxygen peer handshake
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. This diagnostic cannot authorize execution.
#
#  python3 -IB scripts/tools/oxygen_startup_diagnostic.py
#  No arguments. Two local processes read small disposable markers and print
#  JSON lines. No site paths, job submission, worker or real approvals.
# ==============================================================================

"""Offline companion to the pinned Step 18E.3A harness. Stop at startup."""

import time

ENTERED = time.monotonic_ns()

import hashlib
import json
from multiprocessing.connection import wait
import os
from pathlib import Path
import re
import stat
import sys

PROBE_PIN = "de355d522cb92037bd7c81b391f385fbca57b750096f17e2f56ce881361009fa"
FIELDS = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns",
          "st_uid", "st_mode", "st_nlink")
STARTUP_SECONDS = 12


# ==============================================================================
#  1. Record rank entry and individual read observations before any handshake
# ==============================================================================

def event(rank, phase, **details):
    record = dict(rank=rank, phase=phase, host=os.uname().nodename, pid=os.getpid(),
                  utc_ns=time.time_ns(), elapsed_ns=time.monotonic_ns() - ENTERED, **details)
    sys.stdout.write(json.dumps(record, sort_keys=True) + "\n")
    sys.stdout.flush()


def attributes(info):
    return {key: getattr(info, key) for key in FIELDS}


def differences(before, after):
    return {key: [before[key], after[key]] for key in FIELDS if before[key] != after[key]}


def observe_marker(rank, store, root, expected):
    """Collect evidence for the very same read, including on rejection."""
    path = root / "fixture"
    started = time.monotonic_ns()
    samples = {}
    elapsed = {}
    changed = {}
    actual = None
    phase = "path_before"
    event(rank, "read_start", store=store, expected_sha256=expected)

    def sample(label, info):
        samples[label] = attributes(info)
        elapsed[label] = time.monotonic_ns() - started
        delta = differences(samples["path_before"], samples[label])
        if delta:
            changed[label] = delta

    try:
        if not path.is_absolute() or path.resolve(strict=True) != path:
            raise ValueError("Redirected marker")
        before = path.lstat()
        sample(phase, before)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid()
                or before.st_mode & 0o077 or before.st_nlink != 1):
            raise ValueError("Unsafe diagnostic marker")

        phase = "fd_open"
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            opened = os.fstat(fd)
            sample(phase, opened)
            if not os.path.samestat(before, opened) or changed:
                raise ValueError("Marker changed before read")
            phase = "content"
            actual = hashlib.sha256(stream.read()).hexdigest()
            elapsed[phase] = time.monotonic_ns() - started
            phase = "fd_after"
            sample(phase, os.fstat(fd))
            phase = "path_after"
            sample(phase, path.lstat())

        phase = "compare"
        if changed or actual != expected:
            raise ValueError("Unstable marker or wrong content")
    except Exception as error:
        event(rank, "read_failed", store=store, operation=phase, error=type(error).__name__,
              errno=getattr(error, "errno", None), samples=samples, changed=changed,
              expected_sha256=expected, actual_sha256=actual, sample_elapsed_ns=elapsed)
        raise
    event(rank, "read_verified", store=store, samples=samples, changed=changed,
          expected_sha256=expected, actual_sha256=actual, sample_elapsed_ns=elapsed)


# ==============================================================================
#  2. Exercise only startup with the unchanged harness and local fixtures
# ==============================================================================

def harness():
    source = Path(__file__).resolve().with_name("oxygen_cross_node.py")
    if source.is_symlink() or hashlib.sha256(source.read_bytes()).hexdigest() != PROBE_PIN:
        raise ValueError("Unexpected cross-node diagnostic")
    sys.path.insert(0, str(source.parent))
    import oxygen_cross_node as probe
    if Path(probe.__file__).resolve() != source:
        raise ValueError("Wrong diagnostic module")
    return probe


def inspect_markers(probe, run, rank):
    if rank not in ("A", "B") or not re.fullmatch("[a-f0-9]{32}", run.nonce):
        raise ValueError("Wrong rank or diagnostic identity")
    if len(run.roots) != len(probe.STORES):
        raise ValueError("Incomplete diagnostic roots")
    for root, store in zip(run.roots, probe.STORES):
        event(rank, "root_check", store=store)
        probe.adm.private(root)
        if root.name != f"probe-{run.nonce}-{store}":
            raise ValueError("Wrong diagnostic root")
        observe_marker(rank, store, root, probe.rec.digest([run.nonce, store]))


def pinned_validation(probe, run, rank):
    """Report the original reader's failing comparison without reopening a marker."""
    try:
        run.validate()
    except ValueError as error:
        # The pinned reader retains both operands in its exception frame.
        # Never serialize the frame, marker bytes or an inferred sample source.
        frame = error.__traceback__
        while frame and frame.tb_frame.f_code is not probe.adm.read.__code__:
            frame = frame.tb_next
        if frame:
            values = frame.tb_frame.f_locals
            for root, store in zip(run.roots, probe.STORES):
                if values.get("path") == root / "fixture" and "info" in values and "after" in values:
                    before = attributes(values["info"])
                    after = attributes(values["after"])
                    event(rank, "pinned_rejection", store=store, before=before, after=after,
                          changed=differences(before, after), expected_sha256=values.get("expected"),
                          actual_sha256=values.get("actual"))
                    break
        raise


def local_peer(nonce, roots, rank):
    event(rank, "entered", python=sys.version.split()[0])
    phase = "load"
    try:
        probe = harness()
        probe.offline_only([])
        run = probe.Run(nonce, roots)
        phase = "markers"
        inspect_markers(probe, run, rank)
        # A successful trace cannot replace the original validation. A failed
        # trace ends here without another read or any readiness signal.
        phase = "pinned_validation"
        event(rank, phase)
        pinned_validation(probe, run, rank)

        phase = "exchange"
        event(rank, "exchange_start", limit_s=STARTUP_SECONDS)
        run.signal("diagnostic-" + rank, rank)
        other = "B" if rank == "A" else "A"
        start = time.monotonic_ns()
        observed = run.wait("diagnostic-" + other, timeout=STARTUP_SECONDS)
        duration = time.monotonic_ns() - start
        if duration >= STARTUP_SECONDS * 10**9:
            raise TimeoutError("Late peer evidence")
        if observed != other:
            raise ValueError("Wrong peer identity")
        event(rank, "exchange_verified", wait_ns=duration)
    except Exception as error:
        event(rank, "stopped", operation=phase, error=type(error).__name__)
        raise


def supervise(peers):
    """Notice a failed rank before waiting out the other rank's timeout."""
    children = []
    deadline = time.monotonic() + 30
    try:
        for child in peers:
            event("driver", "launching", peer=child.name)
            child.start()
            children.append(child)
            event("driver", "spawned", peer=child.name, child_pid=child.pid)
        remaining = {p.sentinel: p for p in children}
        while remaining:
            ready = wait(list(remaining), max(0, deadline - time.monotonic()))
            if not ready:
                raise TimeoutError("Local startup deadline")
            for sentinel in ready:
                child = remaining.pop(sentinel)
                child.join()
                event("driver", "exited", peer=child.name, child_pid=child.pid, exit_code=child.exitcode)
                if child.exitcode != 0:
                    raise RuntimeError(f"Startup failed on {child.name}")
    finally:
        for child in children:
            if child.is_alive():
                child.kill()
            child.join()


def main(args):
    probe = harness()
    probe.offline_only(args)
    with probe.disposable() as run:
        children = [probe.SPAWN.Process(target=local_peer, args=(run.nonce, run.roots, rank), name=rank)
                    for rank in ("A", "B")]
        supervise(children)
    event("driver", "local_startup_only", cleanup="verified")


if __name__ == "__main__":
    main(sys.argv[1:])
