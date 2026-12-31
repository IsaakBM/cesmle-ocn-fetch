#!/usr/bin/env python3
# ==============================================================================
#  Rehearse an oxygen storage handoff between two single-node batch jobs
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. No scheduler access or production authorization.
#
#  python3 -IB scripts/tools/oxygen_sequential_diagnostic.py
#  No arguments. Two successive local processes use synthetic allocation
#  observations and private temporary files. JSON lines go to standard output.
# ==============================================================================

"""Model completed writer A followed by read-only verifier B, without a peer wait."""

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile


# ==============================================================================
#  1. Retain the startup reader and bind each role to one distinct allocation
# ==============================================================================

SOURCE = Path(__file__).resolve().with_name("oxygen_startup_diagnostic.py")
PIN = "32dec7bf9ecd6e82bfbed159fce99233b3ca865215ed0a2e25267e1119690a6b"
if SOURCE.is_symlink() or hashlib.sha256(SOURCE.read_bytes()).hexdigest() != PIN:
    raise ValueError("Unexpected startup diagnostic")
sys.path.insert(0, str(SOURCE.parent))
import oxygen_startup_diagnostic as trace

if Path(trace.__file__).resolve() != SOURCE:
    raise ValueError("Wrong startup module")
probe = trace.harness()
adm = probe.adm
require = probe.require
NODES = {"A": "hpc-01", "B": "hpc-18"}


@dataclass(frozen=True)
class Job:
    rank: str
    number: str

    def __post_init__(self):
        require(self.rank in NODES and re.fullmatch("[1-9][0-9]*", self.number), "Invalid job")

    @property
    def node(self):
        return NODES[self.rank]

    def name(self, nonce):
        return f"seq-{self.rank}-{nonce[:10]}"

    def check(self, nonce, env, host):
        require(re.fullmatch("[0-9a-f]{32}", nonce), "Invalid run identity")
        require(host in (self.node, self.node + ".grit.ucsb.edu")
                and env.get("SLURM_JOB_NODELIST") in (self.node, self.node + ".grit.ucsb.edu")
                and env.get("SLURM_JOB_ID") == self.number
                and env.get("SLURM_JOB_NAME") == self.name(nonce)
                and env.get("SLURM_JOB_PARTITION") == "grit_nodes"
                and env.get("SLURM_JOB_NUM_NODES") == env.get("SLURM_NTASKS") == "1"
                and env.get("SLURM_CPUS_PER_TASK") == "1"
                and env.get("SLURM_RESTART_COUNT", "0") == "0"
                and not any(key.startswith("SLURM_ARRAY_") for key in env),
                "Unexpected single-node allocation")

    def terminal_row(self, nonce):
        return (self.number, self.name(nonce), self.node, "grit_nodes", "0", "COMPLETED", "0:0")


@dataclass(frozen=True)
class Outcome:
    exit_code: int
    active: tuple
    accounting: tuple
    digest: str

    def confirm(self, job, nonce):
        require(self.exit_code == 0 and self.active == ()
                and self.accounting == (job.terminal_row(nonce),)
                and re.fullmatch("[0-9a-f]{64}", self.digest), "Unresolved job outcome")


# ==============================================================================
#  2. Write fresh markers and close a run-specific record, then verify separately
# ==============================================================================

def check_layout(run):
    require(re.fullmatch("[0-9a-f]{32}", run.nonce) and len(run.roots) == len(probe.STORES),
            "Invalid layout")
    for root, store in zip(run.roots, probe.STORES):
        require(root.name == f"probe-{run.nonce}-{store}", "Unexpected fixture name")
        adm.private(root.parent)


def manifest(run, writer):
    """Recompute all expected values independently of the shared receipt."""
    require(writer.rank == "A", "Wrong writer")
    entries = {}
    for root, store in zip(run.roots, probe.STORES):
        adm.private(root)
        info = root.lstat()
        marker = (root / "fixture").lstat()
        require(stat.S_IMODE(info.st_mode) == 0o700 and stat.S_IMODE(marker.st_mode) == 0o400,
                "Wrong fixture permissions")
        entries[store] = dict(root_inode=info.st_ino, marker_inode=marker.st_ino,
                              sha256=probe.rec.digest([run.nonce, store]))
    return adm.encode(dict(nonce=run.nonce, writer=writer.number, node=writer.node,
                           runtime=sys.version.split()[0], stores=entries))


def inspect(run, rank):
    trace.inspect_markers(probe, run, rank)
    trace.event(rank, "pinned_validation")
    trace.pinned_validation(probe, run, rank)


def write(run, writer):
    require(writer.rank == "A", "Wrong writer")
    check_layout(run)
    for root, store in zip(run.roots, probe.STORES):
        root.mkdir(mode=0o700)
        adm.private(root)
        adm.sync(root.parent)
        # Make the first read the instrumented read, including on SB5.
        fd = os.open(root / "fixture", os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o400)
        with os.fdopen(fd, "wb") as stream:
            stream.write(adm.encode([run.nonce, store]))
            stream.flush()
            os.fsync(stream.fileno())
        adm.sync(root)
    inspect(run, "A")
    return adm.create(run.roots[0] / "writer.json", manifest(run, writer), 0o400)


def check_record(run, writer, digest):
    check_layout(run)
    adm.private(run.roots[0])
    path = run.roots[0] / "writer.json"
    require(re.fullmatch("[0-9a-f]{64}", digest) and stat.S_IMODE(path.lstat().st_mode) == 0o400,
            "Invalid writer record")
    require(adm.read(path, digest) == manifest(run, writer), "Writer identity or fixture mismatch")


def verify(run, writer, verifier, outcome):
    require(verifier.rank == "B" and verifier.number != writer.number, "Wrong verifier")
    outcome.confirm(writer, run.nonce)
    check_record(run, writer, outcome.digest)
    inspect(run, "B")
    check_record(run, writer, outcome.digest)
    return outcome.digest


# ==============================================================================
#  3. Simulate two batch entries locally, with an independent result channel
# ==============================================================================

@contextmanager
def disposable():
    probe.offline_only([])
    nonce = secrets.token_hex(16)
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="oxygen-sequential-") as directory:
        base = Path(directory).resolve(strict=True)
        roots = tuple(base / f"probe-{nonce}-{store}" for store in probe.STORES)
        yield probe.Run(nonce, roots)
    require(not os.path.lexists(base), "Temporary fixture remains")


def local_entry(run, job, writer, outcome, channel):
    probe.offline_only([])
    os.umask(0o077)
    trace.event(job.rank, "local_entry", simulated_node=job.node, simulated_job=job.number)
    env = dict(SLURM_JOB_ID=job.number, SLURM_JOB_NAME=job.name(run.nonce),
               SLURM_JOB_PARTITION="grit_nodes", SLURM_JOB_NODELIST=job.node,
               SLURM_JOB_NUM_NODES="1", SLURM_NTASKS="1", SLURM_CPUS_PER_TASK="1")
    with channel:
        try:
            job.check(run.nonce, env, job.node)
            if job.rank == "A":
                require(job == writer and outcome is None, "Unexpected predecessor")
                digest = write(run, job)
            else:
                digest = verify(run, writer, job, outcome)
            trace.event(job.rank, "finished", writer_sha256=digest)
            channel.send_bytes(digest.encode("ascii"))
        except Exception as error:
            trace.event(job.rank, "stopped", error=type(error).__name__)
            raise


def local_job(run, rank, predecessor):
    """Only a normal exit with an independent positive report models success."""
    probe.offline_only([])
    job = Job(rank, {"A": "101", "B": "102"}[rank])
    writer, outcome = (job, None) if predecessor is None else predecessor
    reader, sender = probe.SPAWN.Pipe(duplex=False)
    with reader, sender:
        child = probe.SPAWN.Process(target=local_entry, args=(run, job, writer, outcome, sender))
        child.start()
        sender.close()
        try:
            child.join(30)
            require(child.exitcode == 0, "Local job failed or timed out")
            digest = reader.recv_bytes(64).decode("ascii")
            trace.event("driver", "local_exit", role=job.rank, child_pid=child.pid, exit_code=0)
            return job, Outcome(child.exitcode, (), (job.terminal_row(run.nonce),), digest)
        finally:
            if child.is_alive():
                child.kill()
            child.join()
            child.close()


def sequence(run, launch):
    """Each launch returns its assigned job identity and independent observations."""
    writer, first = launch(run, "A", None)
    require(writer.rank == "A", "Wrong writer")
    first.confirm(writer, run.nonce)
    check_record(run, writer, first.digest)
    trace.event("driver", "writer_confirmed", writer_sha256=first.digest)
    verifier, last = launch(run, "B", (writer, first))
    require(verifier.rank == "B" and verifier.number != writer.number, "Wrong verifier")
    last.confirm(verifier, run.nonce)
    require(last.digest == first.digest, "Verifier reported a different record")
    check_record(run, writer, first.digest)


def main(args):
    probe.offline_only(args)
    with disposable() as run:
        sequence(run, local_job)
    trace.event("driver", "local_sequential_only", cleanup="verified", hosts=1)


if __name__ == "__main__":
    main(sys.argv[1:])
