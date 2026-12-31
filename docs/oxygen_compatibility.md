# Step 18D · External oxygen submission adapter

**Offline review only.** This step connects the recovery-v3 oxygen controllers
to the exact interface 2 launcher pair exercised in Step 18C.2. It does not
approve a production run or establish that retained group 8 is recoverable.
Nothing installs into the kit, changes the shared environment repository or
rewrites the scientific workers, receipts, journals or checkpoints.

## Reproduce the offline checks

Run from the CESM checkout with Python 3.9 or later. The four contract tests
use only the standard library. For the full suite, point `KIT` at the extracted
private recovery-v3 directory containing `OPS_SHA256SUMS` and `LAUNCHERS` at the
directory containing the reviewed `submit_slurm.py` and `run_slurm.py`.
Use local paths. No network, Slurm, scientific packages or Pixi installation
are needed. The integration tests also use Bash and system utilities including
`sha256sum`. They require a private temporary location outside `/tmp`.

```bash
OXYGEN_TEST_KIT="${KIT:?Set the local kit directory}" \
OXYGEN_TEST_LAUNCHERS="${LAUNCHERS:?Set the local launcher directory}" \
python3 -EsB scripts/tools/test_oxygen_compatibility.py -v
```

Expect 15 passing tests. A run with 11 skipped tests checks only the contract.
The [test suite](../scripts/tools/test_oxygen_compatibility.py) copies verified
files to a disposable home, runs the original wrappers and controller logic,
and uses the shared submission and batch launchers with synthetic evidence.
Local stand-ins replace the scheduler, site storage, Pixi activation, native
probes, scientific imports and calculations. A marker records the manual
worker handoff. All deliberately damaged files are temporary copies.

The tests cover both submission forms, isolation of group 8, rejection of a
damaged validation receipt, queue conflict, lost adapter, changed evidence,
changed code or settings, ambiguous replies, the full 152-group array and a
sparse restart with capacity review. One simulated task fails node preflight
before Python admission. Supplying a matching failure record to the next task
makes the original controller record a halt and reject the following task.
The simulation supplies that record immediately. Real accounting visibility
and timing remain untested.

## Operator interface for review

Use `python3 -IB scripts/tools/oxygen_compatibility.py --help` to inspect the
[adapter](../scripts/tools/oxygen_compatibility.py) without accessing a kit.
All paths must be absolute. The installation and site evidence stay private.

| Input | Meaning |
| --- | --- |
| `--launchers` | Directory containing the two scripts verified against the Step 18C.2 report |
| `--source`, `--release`, `--pixi` | Original activation snapshot, installed Linux release and Pixi executable |
| `--evidence` | Original Step 16 node audit directory. The later diagnostic inventory serves a different purpose |
| `--work` | Existing owner-only shared directory outside temporary system storage, kits, recovery state, evidence, source and release. The controller must be able to execute private tools here |
| `--slurm-bin` | Trusted site directory containing native scheduler commands |
| `--eligible` | Repeat once per independently reviewed capacity candidate. Supply one or two exact audited scheduler names. A passing software audit alone says nothing about current capacity |

The controller defaults to its own preview. It checks the local installation,
writes private diagnostics and may read current receipts. It never calls
`sbatch --test-only` or submits in preview mode. **Never copy the original
controller's printed sbatch line into a shell.** It shows the legacy request
before translation.

| Controller | Preserved boundary |
| --- | --- |
| `03` | Fresh group 8 validation only. Existing group 8 state blocks live validation |
| `04 GROUPS` | Ordered group indices or spans, up to 12 groups and two slots. Group 8 runs alone. Validation is bounded by slots. The controller retains all publication and recovery checks |
| `07` | Original remaining-group selection and admission gate. Group 8 stays outside the array. The original controller checks prior publications, explicit resume and capacity review for three or four slots |

No flag implying approval is added. Live submission requires explicit
`--reviewed` and `--submit`. Publication additionally requires `--apply`.
The adapter rejects a throttle larger than the number of selected groups.
For 07 the final selection is available only after the controller saves its
intent. A rejected or uncertain request can therefore leave a pending intent.
Preserve it and reconcile the queue, accounting and controller state before
any further decision. There is no automatic retry or fallback.

## What crosses the boundary

1. The adapter checks the pinned operations inventory, the worker inventory
   and the original worker fingerprint. It checks the release receipt, lock,
   activation sources, audited submission host, CPU and core environment
   before starting the original Bash wrapper.
2. Only that controller receives a temporary command path. Its private
   `sbatch` accepts the bounded or remaining request under the original locks.
   For 07 the requested groups, slots, capacity decision and plan hash must
   match the still-unassigned, checksummed intent. No plan is regenerated.
3. The shared launcher uses a separate path to the real scheduler. It
   reconciles the partition with the release audit and additional exclusions.
   The original one-node, one-task, two-CPU, 512 GiB, 48-hour request, job name,
   no-requeue policy, exclusions and array throttle remain in force. Ranges
   expand to the same explicit indices.
4. The scheduler receives `--export=NIL`. A private settings record binds
   `ocean-core`, the original Bash script, exact arguments and script checksum
   to `O2_BUNDLE_SHA256` and, for 07 only, `O2_PLAN_SHA256`. The launcher checks
   the settings and script again after allocation and runs its restricted child
   probes. The original script returns to the private kit via `SLURM_SUBMIT_DIR`
   and sets its own thread limits. The controller receives only a confirmed
   parsable scheduler reply.
5. Keep the private attempt directory for the full job lifetime and review.
   It holds launcher copies, controller checks, settings and, for scheduled
   tasks, the original log basenames and separate preflight reports. The
   controller's temporary command path is removed on normal exit.

## Evidence still needed

Step 18C.2 used small diagnostics. Those results and these offline checks
leave live oxygen integration, actual failed-task accounting, filesystem
writes, quotas, retained-file hashes, scientific equivalence, checkpoint
recovery and publication unverified. Keep the original validation and
recovery state untouched pending separate review.

OpenAI Codex developed the adapter and simulations for Isaac Brito-Morales.
Human review and any live authorization remain separate.
