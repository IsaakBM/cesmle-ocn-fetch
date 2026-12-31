# Sequential oxygen diagnostic · First visibility on SB5

The [diagnostic wrapper](../scripts/tools/oxygen_sequential_visibility.py)
covers the first confirmation of the writer only. It has no command-line
entry point or submission function. Job 1378355 and its saved wrapper remain
unchanged. The failed lookup was for the new SB5 directory on the observing
host. Its later appearance establishes neither the cause nor a safe delay.

## Offline checks

Run from the repository root outside a scheduler with no oxygen settings.

```bash
python3 -IB scripts/tools/test_oxygen_sequential_visibility.py -v
python3 -IB scripts/tools/test_oxygen_sequential_diagnostic.py -v
```

All 22 [visibility checks](../scripts/tools/test_oxygen_sequential_visibility.py)
and 12 existing sequential checks passed on Python 3.9.6 and 3.14.6.
A separate local integration check used the saved site wrapper with synthetic
accounting, CPU, mount and ACL observations. The initial lookup failed while
the directory was hidden. After its appearance the original verifier consumed
the evidence and strict final confirmation passed. External commands were
blocked. This check borrowed the saved review fixture in memory only.

## Contract for a future reviewed site wrapper

1. Call `confirm_writer(site, number)` once for the first writer gate. The
   site supplies the existing binding, closure, directory, ACL and inventory
   checks for the new run. Preserve source pins and validate actual placement.
   Use fresh identities and paths. Never reuse the saved run's constants.
2. Require clean accounting and queue absence, the complete writer trace
   and the log's independent SHA-256. Check the canonical receipt, run,
   job, host, runtime, inode inventory and deterministic marker hashes.
   Verify home and scratch before waiting. Receipt validation at this point
   deliberately avoids stat calls on the new SB5 child.
3. Under the trusted private SB5 parent observe only the first appearance
   of the exact new directory and its fixture. Only a direct child lookup
   returning ENOENT with an empty parent listing permits a delay. A positive
   listing with a failed lookup is contradictory. Check parent identity and
   ACLs around each lookup. Compare device numbers only within the observer.
4. Use one 60-second monotonic budget across both names. Back off from
   250 ms to at most 2 seconds. Log observations on stderr. Reject late
   responses. A blocked filesystem call can outlast the deadline. The
   observer cannot interrupt kernel I/O and never accepts a late lookup.
   Retain the independent scheduler time limit.
5. After visibility, repeat site binding, closure and receipt checks. Require
   the original root checks, full record reconstruction and pinned validation
   of all three markers. Only then return the original handoff fields. Leave
   verifier startup and final pair confirmation strict. Never restart the
   wait on disappearance, conflict, permission error, changed metadata,
   checksum failure, timeout or any other exception.

The interval is an experimental limit. No wait applies to scientific inputs,
approvals, claims, checkpoints, accounting, publication or recovery. A new
site review and separate live authorization are required before any pair
runs. Simulated timing cannot establish NFS behavior, cross-node locking,
durability or production readiness.

OpenAI Codex prepared the offline diagnostic and checks for Isaac Brito-Morales.
