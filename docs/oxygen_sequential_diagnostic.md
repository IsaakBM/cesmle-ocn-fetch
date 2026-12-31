# Oxygen startup diagnostic with sequential single-node jobs

The [offline driver](../scripts/tools/oxygen_sequential_diagnostic.py) models
a writer on hpc-01 followed by a verifier on hpc-18. It runs two local
processes on one host. It accepts no paths or options and rejects scheduler
and oxygen settings. There is no scheduler client or live mode.

```bash
python3 -IB scripts/tools/oxygen_sequential_diagnostic.py
python3 -IB scripts/tools/test_oxygen_sequential_diagnostic.py -v
```

## Evidence required for each handoff

1. The writer exclusively creates three private roots and markers for the
   current random run ID. It syncs files and directories, then uses the
   [startup reader](oxygen_startup_diagnostic.md) and pinned validation.
   It closes a read-only record binding the run, job, node, Python version,
   root and marker inodes and expected content digests. It reports the
   record SHA-256 separately through a local pipe.
2. The driver joins the writer before considering the verifier. It requires
   a successful exit, an empty active queue, exactly one matching allocation
   with zero restarts and `COMPLETED` / `0:0`, and a valid record matching
   the independent digest and reconstructed expectations. Queue and
   accounting observations are synthetic. The driver never retries.
3. The verifier requires a distinct job ID, rechecks writer closure, checks
   the record before and after reading, and independently verifies all
   three full marker hashes and metadata. It writes no shared state.
   The driver requires successful verifier closure and matching evidence
   before reporting success and verified cleanup.

All 12 [focused checks](../scripts/tools/test_oxygen_sequential_diagnostic.py)
passed on Python 3.9.6 and 3.14.6. They cover ordering, incorrect allocation
or host, interrupted and ambiguous outcomes, altered records, replacement
files, restored-mtime equal-size corruption on every store and pinned reader
rejection. The four existing dependencies retained their SHA-256 pins.
The simulated stores are ordinary local directories.

## Next decision

Separately authorize a reviewed site wrapper and one isolated pair of short
single-node jobs. Recheck eligibility, CPU and runtime compatibility, code
pins, private staging, mounts and ACLs first. Use one direct batch entry per
node with one task, one CPU, no requeue and no multi-node step. Bind each
role to actual host and allocation data. Prepare a private parent on each
store for the writer. Capture the digest independently from the writer log
and verify actual queue and accounting evidence before submitting B.
Stop on unknowns. Collect both logs and verify cleanup of only this run's
fixtures after closure.

A live pass would demonstrate sequential visibility after normal writer
exit on the tested mounts. It cannot establish competing lock exclusion,
lock recovery after death, one-time approval under contention or resilience
to storage failure. Those concurrency checks need bounded overlap in a
separately authorized experiment. The original launch failures remain
unexplained. The scientific workflow, Pixi and CPU checks, checkpoint rules
and [admission block](oxygen_admission.md) remain unchanged.

OpenAI Codex prepared this diagnostic and the local checks for Isaac
Brito-Morales.
