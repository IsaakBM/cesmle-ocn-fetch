# Step 18E.3A · Oxygen admission rehearsal

Run from the CESM checkout outside a job, without scheduler or oxygen settings.
Use Python 3.9 or later. The [driver](../scripts/tools/oxygen_cross_node.py)
accepts no paths or arguments and checks the SHA-256 pins of the two
[Step 18E.1D libraries](oxygen_admission.md). No installed kit is needed.

```bash
python3 -IB scripts/tools/oxygen_cross_node.py
python3 -IB scripts/tools/test_oxygen_cross_node.py -v
```

Expect a local JSON result with one reservation, zero interrupted replays and
verified cleanup. The [seven tests](../scripts/tools/test_oxygen_cross_node.py)
also inject broken exclusion, stale signals, changed approval or closure,
a torn journal tip and altered preflight bytes.

## What the two peers verify

Both peers run on one host. Three private directories under a newly allocated
temporary root represent home, scratch and SB5 temporary storage. The local
driver removes the disposable fixtures on exit. No real workflow state,
operator decision, worker or scheduler participates.

| Boundary | Required observation |
| --- | --- |
| Shared control state | A peer holding all six locks excludes its rival from each lock. Ownership transfers after normal release and abrupt process exit. |
| Visibility | Each peer reads the other's bytes. An 8 KiB rewrite with restored mtime fails the old SHA-256 and matches the new one on each simulated store. |
| Approval | The winner waits for its rival's actual lock denial. Both peers verify one successor, the same closure and journal head. Later reuse fails. |
| Interrupted reservation | A child exits after durable consumption and before successor creation. The other peer verifies the complete record, reacquires the locks and cannot replay approval. |
| Monitor restart | A child exits after a synthetic guarded return. Missing accounting keeps the next marker withheld. Matching terminal evidence closes 152, allows 2 once and keeps 9 withheld. |

## Separate live decision

The peer protocol exchanges bounded, run-specific file signals. The local
driver supplies both peers. A separately reviewed site wrapper would need
to bind one peer to each of hpc-01 and hpc-10 in one short allocation, check
distinct hosts and private roots on the intended mounts, then collect both
matching completion reports. Stop on any mismatch, timeout or ambiguous
outcome. Preserve failed diagnostic evidence for review and verify cleanup
after success. No live launcher or scheduler command is included here.

This rehearsal cannot establish cross-node visibility, storage-server
durability, operator identity or production readiness. OpenAI Codex prepared
the diagnostic and synthetic checks for Isaac Brito-Morales.
