#!/usr/bin/env python3
# ==============================================================================
#  Check the assigned Group 8 Batch 4 worker before the pinned restoration driver
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. Live use requires separate approval.
#
#  /usr/bin/python3 -IBS scripts/tools/oxygen_restore_preflight.py "$ACCOUNT"
#
#  The private wrapper supplies the reviewed account independently of Slurm.
#  Read Linux mount metadata and the user's queue. Print fixed check names
#  and safe results to stderr. No file writes, submission or driver execution.
# ==============================================================================

"""Read-only startup gate. Success still requires the unchanged pinned driver."""

import os
from pathlib import Path
import pwd
import re
import subprocess
import sys


# ==============================================================================
#  1. Identify the filesystem reached by the worker, including automounts
# ==============================================================================

class Rejected(ValueError):
    """A fixed diagnostic suitable for the private worker log."""


def filesystem(fdinfo, mountinfo):
    """Match the open directory's Linux mount ID, independent of display order."""
    ids = [line.split()[1:] for line in fdinfo.splitlines() if line.startswith("mnt_id:")]
    if len(ids) != 1 or len(ids[0]) != 1 or not ids[0][0].isdigit():
        raise Rejected("missing or ambiguous mount ID")
    rows = [line for line in mountinfo.splitlines() if line.startswith(ids[0][0] + " ")]
    if len(rows) != 1:
        raise Rejected("missing or ambiguous mount record")
    fields = rows[0].partition(" - ")[2].split()
    if len(fields) != 3:
        raise Rejected("invalid mount record")
    return fields[0]


def mounted(path):
    # Resolve the archive directory below the automount before reading the
    # mount table. An autofs placeholder alone cannot qualify as NFSv4.

    if path.resolve(strict=True) != path:
        raise Rejected("redirected directory")
    fd = os.open(path, os.O_PATH | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        info = Path(f"/proc/self/fdinfo/{fd}").read_text()
        table = Path("/proc/self/mountinfo").read_text()
        if not os.path.samestat(os.fstat(fd), path.lstat()):
            raise Rejected("directory changed")
        return filesystem(info, table)
    finally:
        os.close(fd)


# ==============================================================================
#  2. Keep probes bounded and omit private command output from failures
# ==============================================================================

def query(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True,
                          timeout=15, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}).stdout


def queue_clear(account, job):
    rows = query("/usr/bin/squeue", "-h", "-u", account, "-o", "%i|%j")
    own = 0
    for line in rows.splitlines():
        number, sep, name = line.partition("|")
        if not sep or not number.strip() or not name.strip():
            raise Rejected("malformed queue row")
        if number.strip() == job:
            own += 1
            if name.strip() != "oxygen-g8-r2b4":
                raise Rejected("unexpected job name")
        elif re.search(r"(^|[-_])(o2|oxygen|g8)([-_]|$)", name.strip(), re.I):
            raise Rejected("competing job")
    if own != 1:
        raise Rejected("missing or duplicate current job")
    return True


def check(label, probe, expected=True):
    print(f"CHECK {label}", file=sys.stderr, flush=True)
    try:
        observed = probe()
        if observed != expected:
            reason = "mismatch"
            if label.startswith("mount "):
                kind = observed if observed in {"beegfs", "tmpfs", "nfs4", "autofs"} else "other"
                reason = f"expected {expected}, observed {kind}"
            raise Rejected(reason)
    except subprocess.TimeoutExpired:
        reason = "timeout"
    except subprocess.CalledProcessError as error:
        reason = f"command exit {error.returncode}"
    except OSError as error:
        reason = f"OS error {error.errno}"
    except Rejected as error:
        reason = str(error)
    except Exception as error:
        reason = type(error).__name__
    else:
        print(f"PASS {label}", file=sys.stderr, flush=True)
        return
    raise SystemExit(f"STOP {label} — {reason}")


# ==============================================================================
#  3. Admit only the reviewed single worker, then return to the private wrapper
# ==============================================================================

def preflight(account, env):
    check("account format", lambda: bool(re.fullmatch("[a-z_][a-z0-9_-]*", account)))
    check("effective account", lambda: pwd.getpwuid(os.geteuid()).pw_name, account)
    job = env.get("SLURM_JOB_ID", "")
    check("job ID", lambda: bool(re.fullmatch("[1-9][0-9]*", job)))
    check("node list", lambda: env.get("SLURM_JOB_NODELIST"), "hpc-10.grit.ucsb.edu")
    check("short hostname", lambda: query("hostname", "-s").rstrip("\n"), "hpc-10")
    check("partition", lambda: env.get("SLURM_JOB_PARTITION"), "grit_nodes")
    check("node count", lambda: env.get("SLURM_JOB_NUM_NODES"), "1")
    check("restart count", lambda: env.get("SLURM_RESTART_COUNT", "0"), "0")
    check("no array", lambda: not any(k.startswith("SLURM_ARRAY_") for k in env))
    check("mount scratch", lambda: mounted(Path("/home/hpc-scratch") / account), "beegfs")
    check("mount shared memory", lambda: mounted(Path("/dev/shm")), "tmpfs")
    check("mount archive", lambda: mounted(Path("/home/SB5/archive")), "nfs4")
    check("queue", lambda: queue_clear(account, job))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("STOP expected one reviewed account")
    preflight(sys.argv[1], os.environ)
