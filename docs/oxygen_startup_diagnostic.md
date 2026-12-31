# Step 18E.3B · Offline startup diagnostic

## What job 1378194 establishes

The saved evidence matched SHA-256
`83149ce20913933105620c4eae7d60cff49402d3a00e058dd1400fe10714cdc2`.
All five source pins and the three saved marker digests also matched.

The submission record and accounting start are one second apart at their
reported precision. Slurm recorded 181 seconds for the cancelled step,
259 seconds for the timed-out allocation and 289 seconds for the cancelled
batch. These durations include shutdown. They cannot establish how long
either Python process took to start.

Rank 0 rejected the SB5 temporary marker during the first validation, before
the wrapper printed its binding record or began waiting for its peer. Neither
rank logged a binding record. The second rank's progress is unknown. The
failure preceded the final digest comparison. The saved 47-byte marker and
its single metadata sample came from later readback. They cannot identify
the original differing field, establish a byte change or explain the timeout.

## Local reproduction

Run outside a scheduler with no oxygen or scheduler settings.

```bash
python3 -IB scripts/tools/oxygen_startup_diagnostic.py
python3 -IB scripts/tools/test_oxygen_startup_diagnostic.py -v
```

The [companion diagnostic](../scripts/tools/oxygen_startup_diagnostic.py)
uses two local processes and disposable roots. It emits JSON lines for driver
launch, rank entry, root checks, marker reads, original validation, peer
exchange and exit. Compare monotonic durations within each process. UTC
timestamps help correlate events across logs.

Each marker read compares pathname metadata before opening, the opened
descriptor, the descriptor after reading and the final pathname. Changes
are reported as field-specific before/after pairs, including device, inode,
size, nanosecond mtime and ctime. A completed read also reports actual and
expected SHA-256. Rejection before reading leaves the actual digest empty.
The diagnostic stops on the first failure.

An initial pass still requires the unchanged harness validation. If that
second check rejects a comparison, the diagnostic extracts its two original
operands from the pinned reader's exception frame. It never rereads a failed
marker or infers which post-read source supplied the operand.

The local driver observes either child's exit and stops a waiting sibling
on failure. It rejects late responses even if a read returns after the
12-second deadline. No delay, retry or longer grace period was added.
The extra observation can affect cache state. A successful local run cannot
establish site behavior or resolve the original failure.

All 11 [focused tests](../scripts/tools/test_oxygen_startup_diagnostic.py)
passed on Python 3.9.6 and 3.14.6. Both local runs verified cleanup. The
original evidence, harness, site wrapper and admission libraries remain
unchanged. OpenAI Codex prepared the diagnostic and tests for Isaac
Brito-Morales. A site adaptation and any live test require separate review
and authorization.
