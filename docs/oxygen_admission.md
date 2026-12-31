# Steps 18E.1C and 18E.1D · Supervised oxygen admission

**Offline only. Production remains blocked.** This candidate covers controller
07 with one outstanding array element. The live entry points stop at
`site_required()` before submission, scheduler access, release or scientific
execution. No CLI flag or environment variable enables them. Cross-node
locking, visibility and durability have not been established.

## Reproduce the checks

Use Python 3.9 or later from the CESM checkout. Set `KIT` to the extracted
private recovery-v3 directory with its original archive beside it. Set
`ENV_REPO` to the local scientific-computing-environments checkout containing
the frozen lock, interface 2 and the interface 3 pair. The tests also use the
[Step 18E.1 fixture requirements](oxygen_validation.md). Start outside Slurm
without scheduler or oxygen environment variables.

```bash
export OXYGEN_TEST_KIT="${KIT:?Select the local recovery-v3 directory}"
export OXYGEN_TEST_LAUNCHERS="${ENV_REPO:?Select the environment checkout}/scripts"
python3 -IB scripts/tools/test_oxygen_admission.py -v
python3 -IB scripts/tools/test_oxygen_reconciliation.py -v
```

Expect 30 admission tests and 18 restart tests. The
[admission tests](../scripts/tools/test_oxygen_admission.py) use a
private disposable home, copied kit files, the pinned 07 Python controller and
interface 3 launcher code. They block child processes. Scheduler calls,
scientific imports, native probes, storage and the worker are simulated.
A marker and tiny disposable products exercise the admission and checksum
paths. These tests do not execute the installed site commands or the live
controller shell chain.

The separate [frozen assessment](../scripts/tools/oxygen_validation.py) still
exits 2 for missing, stale and contradictory accounting. Preserve this negative
control. The new tests require that withheld or contradictory evidence cannot
authorize another marker. Successful out-of-order execution uses 152, 2 and 9
from a sparse plan, with independent reconciliation between releases.

## Boundaries

1. The [new adapter](../scripts/tools/oxygen_supervised.py) reserves an attempt
   under `~/.oxygen-admission/` before calling 07. It loads the verified Step 18D
   adapter privately, selects the pinned interface 3 files and retains the
   original plan, group numbers, worker pin, exclusions, resources, one-slot
   throttle, submission directory and no-requeue policy. It stages the guard
   and the admission module in the private attempt. The settings digest binds
   both to the original oxygen pins. The request includes `--hold` and the
   persisted attempt ID. No element is released from the submission path.
2. After the controller returns and releases its locks, the adapter verifies
   that 07 saved the same array and plan. The
   [supervisor](../scripts/tools/oxygen_admission.py) requires every unissued
   element to be individually user-held, checks the controller and records
   the exact release intent **before** requesting release of one element.
   The release acknowledgement does not establish that the task started.
3. The [task guard](../scripts/tools/oxygen_task_guard.py) matches the observed
   job, cluster, allocation, node, original index, plan and task count to the
   linked interface 3 startup and preflight records. It consumes the release
   once, verifies the complete kit and invokes the original remaining-task
   Bash script. The launcher verifies the external guard as its command.
   The oxygen worker fingerprint remains separate and unchanged.
4. A private command path for that child places a narrow accounting check
   at the frozen controller's existing `sacct` call, after the durable claim
   and before scientific work. It requires the exact claim and consistent
   scheduler evidence, then passes native output through unchanged. Historical
   pilot accounting calls retain their original arguments. The controller
   keeps its own accounting, lock, validation and publication checks.
5. On a clean controller return, the guard confirms the finished receipt and
   independently streams all 38 published files through SHA-256 on the compute
   node. It records a guarded return only after this succeeds. The supervisor
   requires the matching receipt, unmodified evidence, absence from the active
   queue and one matching terminal allocation with `COMPLETED` and `0:0` before
   closing that obligation. The following decision rechecks earlier outcomes
   before releasing a successor.

The scheduler contract uses separate [expanded queue observations](https://slurm.schedmd.com/squeue.html)
and [allocation accounting](https://slurm.schedmd.com/sacct.html), including
duplicate records and restart counts. Exact site field formats, including held
reasons, node names and raw allocation IDs, require independent verification.
The supervisor reads scheduler state independently of the original controller.

## Failures and restarts

| Observation | Decision |
| --- | --- |
| No interpreter, startup record or claim, or a stale running row | Outstanding intent remains unresolved. No later release |
| Missing final accounting after a successful guarded return | Wait within the polling budget. Require positive terminal evidence |
| Failed preflight, contradictory rows, duplicate execution, nonzero exit, timeout querying the scheduler or changed identity | Halt and preserve the attempt |
| Lost submission or release reply, interrupted journal update or stale attempt | No retry. Require reconciliation |
| Valid sparse restart | Keep the original remaining indices, a new attempt and the controller's own token, resume checks and prior receipt verification |

Each decision uses an owner-private lock, exclusive numbered events linked
by SHA-256, a separately synced journal tip and a current-attempt pointer.
A stale supervisor cannot act on a superseded attempt. The supervisor releases
its lock during scientific work. A polling deadline leaves outstanding
obligations in place. A hard interruption can leave an incomplete record.
Do not delete, rewrite or manufacture missing evidence. There is no automatic
reset, cancellation or clearance of a failed attempt. An existing legacy
array without a reconciled supervision history requires separate review.

The new entry point accepts only 07. It provides no alternate 03 or 04 path.
The original adapter, launchers and kit entry points remain independent
reference implementations. Direct invocation of an old entry point bypasses
this external protection. Retained recovery and publication decisions remain
with the oxygen workflow owner.

## Step 18E.1D · One fresh reservation

The [restart tests](../scripts/tools/test_oxygen_reconciliation.py) put the
previous controller on disk **before** calling `reserve()`. The earlier
sparse test installed that state after reservation and missed this boundary.
Monitoring the same attempt still uses its existing journal.

1. The [review library](../scripts/tools/oxygen_reconciliation.py) takes the
   existing submission and controller locks, then supervisor ownership and
   nonblocking locks on existing tasks, groups and slots. It checks current
   and archived plans, linked journal tips, startup evidence, scheduler
   history and group receipts. It requires an empty queue and exactly one
   consistent terminal allocation per original index, including cancelled
   holds. A failed allocation remains failed. An unexplained start, active
   claim, controller halt, unassigned array, orphaned history or dirty group
   blocks the review. Recovery of retained work stays separate.
2. The review streams all 38 products for each retained publication, including
   group 8, at the paths specified by the pinned kit. It binds the resulting
   receipt pins, prior outcomes, cluster, eligible nodes and exact remaining
   plan to the closure digest. It cannot grant approval.
3. A restart requires a separate owner-private, read-only decision with the
   operator identity, the action `approve-one-07-restart` and the exact
   closure SHA-256. The adapter also requires an independently supplied
   digest of those decision bytes. This is a local integrity check. Operator
   identity and approval provenance need independent verification before any
   site use. Only the disposable tests create synthetic approvals.
4. Under the same locks the adapter repeats verification and exclusively
   creates a read-only `restart-<previous-plan-sha256>.json` in the admission
   registry. It contains the decision, verified closure and one successor ID.
   This consumes approval before creating that successor. The new journal
   pins the record. A crash, torn record or missing link blocks replay. The
   prior journal stays intact, including any halt.
5. While controller 07 holds its own submission locks, the adapter verifies
   the archived predecessor and evidence again, including content hashes.
   It requires a fresh token, identical approved sparse IDs, receipt pins and
   recheck list. A reused array ID blocks arming. The held array and existing
   one-at-a-time release rules still apply.

These full reads can be expensive. Live admission remains disabled pending
cross-node locking and durability verification. The local tests establish
neither site behavior nor production authorization.

## Filesystem limits and review

The Step 18E.2 BeeGFS observation showed that size, mtime and ctime can all
survive an equal-size rewrite. The new checks read complete content. Metadata
checks are additional evidence. The test rewrites an equal-length product,
restores its mtime and requires a checksum failure. This does not reproduce
the cluster's timestamp resolution. The extra full read has an unmeasured
I/O cost. No performance estimate follows from this simulation.

Single-host locks, flushes, directory syncs and replacement tests do not
establish cross-node exclusion or recovery from a storage outage. No site
validation, quota approval, retained-workspace verification, preservation
acceptance or scientific equivalence follows from these results.

OpenAI Codex developed this candidate and its offline simulations for Isaac
Brito-Morales. Human review and any live authorization remain pending.
