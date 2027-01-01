# Ocean data paper · Offline workflow

The [planner](../scripts/ocean_pipeline.py) reads the
[paper inventory](../data/manifests/paper_products.csv) and prints JSON for
one variable, model/member, scenario, window, resolution and ordered list
of periods. Use `graph` to select inputs and `workflow` to rehearse the
dependencies through a review manifest. The original `plan`, `simulate` and
`replay` commands still cover individual member arrays.
Use [delivery](phase5_delivery.md#plan-a-private-selection) to reconcile a
reviewed source list and preview viewer eligibility. The separate
[netcdf step](phase5_delivery.md#2-organise-originals-once-and-select-native-depths)
creates a fresh private directory of checked originals and slices.
[Derivatives](phase5_delivery.md#3-generate-and-check-derivatives-from-the-same-selection)
reads those slices and writes a second private tree for review.
[Catalogue](phase5_delivery.md#4-recover-selectively-and-switch-only-a-complete-private-catalogue)
runs those same writers with private per-source checkpoints and a local
release pointer. Both use GDAL for rasters and prefer PyArrow for tables.
The [format requirements](phase5_delivery.md#3-generate-and-check-derivatives-from-the-same-selection)
cover the local GDAL fallback.
Only `replay` and `workflow` write disposable simulation records.
None submits work, starts Pixi or opens a scientific recovery directory.

## Reproduce the local example

Use Python 3.9 or later outside a scheduler with no oxygen job settings.
Set `PAPER_NODE_TABLE` to the local Step 16 file `step-16-grit-nodes.csv`.
The default companion checkout is `../scientific-computing-environments`.
The planner accepts `--environments` for another local copy with the same
pins. The tests use the default checkout. The workflow suite reports a skip if
the private node table is unspecified. A skip provides no validation.

From the project root in Bash or zsh, try a salinity selection. On a fresh
selection the second command stops after the first verified handoff.

```bash
args=(--node-table "${PAPER_NODE_TABLE:?Select the saved Step 16 CSV}"
      --variable so --model IPSL-CM6A-LR --scenario ssp245
      --window 2050-2060 --resolution 0p05 --periods whole,DJF)
python3 -IB scripts/ocean_pipeline.py graph "${args[@]}"
python3 -IB scripts/ocean_pipeline.py workflow "${args[@]}" --pause-after verified
python3 -IB scripts/ocean_pipeline.py workflow "${args[@]}"
```

Run the last command again to recheck the same receipts. A complete run
reports groups `4` and `13`, 13 verified tasks and four synthetic format
entries in `simulation.manifest`. Only group `4` reaches the viewer. Check
`simulation.result` explicitly. A `withheld` report leaves work unresolved
even if the command exits normally. No output is a real scientific product.

## What the workflow checks

1. **Select the files.** The [graph builder](../scripts/lib/paper_workflow.py)
   checks the catalogue digest and matches each inventory member, source table,
   experiment, grid, filename, version and SHA-256 declaration. It selects each
   needed historical and future month once per source. July selects July of
   each year. DJF includes the preceding December. Missing or overlapping
   coverage stops the graph. These are filename checks. Decoded calendars,
   actual baseline coverage and scientific values require separate validation.
2. **Check a local download if available.** Add `--verify-source-dir` and an
   absolute directory to `graph` only. It expects selected CMIP6 files directly
   under that directory and streams every byte against the catalogue. Missing,
   redirected or modified inputs fail. This optional read-only result never
   authorizes processing or supplies simulated success.
3. **Share work.** One trusted baseline and one preparation per model serve
   all chosen periods. Each change precedes its matching member field.
   `--model all` selects all five inventory pairs. Whole-window ensemble
   statistics require every selected member. Subannual ensembles stay deferred.
   A single member never stands in for the ensemble. The diagnostic ends at
   delta NetCDF and review. The workflow records each original sparse group
   separately from its local task index. Extra indices start after the full
   period × scenario × window range and have no live scheduling meaning.
4. **Rehearse delivery.** Keep full NetCDF fields and use one shared depth
   or surface selection for GeoTIFF and Parquet. Limit the proposed COG set
   to whole-window 0.05° fields without counts. The inventory describes a
   proposed bounded depth catalogue. Neither the current layer exporters nor
   the pilot delivery workers run here.
5. **Reopen safely.** The [monitor](../scripts/paper_monitor.py) binds the
   selection, source list, script hashes, environment and dependency order.
   Every simulated return binds its input digests. Only verified accounting
   and matching content permit the next release. Interrupted holds, conflicts
   and changed evidence cannot create a replacement. Reuse is confined to
   the same local attempt while its temporary records exist. Distinct model
   or period sets have separate synthetic histories. Rehearsals provide no
   cross-attempt reuse or global resource reservation.

## Original single-member checks

```bash
python3 -IB scripts/ocean_pipeline.py plan \
    --node-table "${PAPER_NODE_TABLE:?Select the saved Step 16 CSV}" \
    --variable thetao --model IPSL-CM6A-LR --scenario ssp245 \
    --window 2050-2060 --resolution 0p05 --periods 07,whole,DJF

python3 -IB scripts/ocean_pipeline.py simulate \
    --node-table "$PAPER_NODE_TABLE" \
    --variable thetao --model IPSL-CM6A-LR --scenario ssp245 \
    --window 2050-2060 --resolution 0p05 --periods 07,whole,DJF

PAPER_NODE_TABLE="$PAPER_NODE_TABLE" python3 -IB -m unittest discover -s tests -v
```

The example retains indices `103,4,13%1`. Group numbers follow the pilot
order of whole window, DJF, MAM, JJA, SON and months 01–12. Within each
period the scenario precedes the window. Group numbers alone cannot
identify a paper task. The plan digest also binds the variable, method,
member, resolution, selected order and source identities.

## Scientific boundaries

| Selection | Rehearsal boundary |
| --- | --- |
| Seven GLORYS fields | Synthetic member and delivery handoffs. Surface variables skip vertical interpolation. Keep per-variable units, masks, scales and bounds from the inventory. |
| zooc | Only the diagnostic change on the prepared 1° grid. No trusted addition or delivery. |
| o2 | Plan only. Preserve paired history, limited fractional decline, flags, support and the optimized worker. Never use the generic main addition as a substitute. |
| chl and ph | Plan only pending chlorophyll units, floor, exclusion mask and derivative checks, and pH convention review. |
| current_speed | Plan only pending component pairing and orientation review. Subannual speed requires magnitudes at each monthly timestep before aggregation. |

The original simulation represents one core element per period. In the
workflow, the dependency checks and local hashes run for real. The worker
return, QC status, CPU assignment and scheduler evidence are synthetic.
The review manifest records scientific QC as pending. No speedup has been
established for other variables.

## How continuation is checked

1. Verify the frozen v1.0.0 release inventory, Pixi manifest, lock and release
   note. Record the expected Linux installation receipt for `rc3-2fccb7e96f99`.
   Verify the separate interface 3 pair using the pinned supervisor's checksums.
   Bind the paper inventory, acquisition catalogue, six core shell workers
   and selected main runners and tools. This subset does not fingerprint a
   future deployable bundle. Recheck these files before each simulated release
   and final completion.
2. Use the pinned historical table for both environment suites and CPU/GDAL
   results. Thirteen nodes passed. Carry forward the conservative exclusions
   hpc-09, hpc-11 and hpc-17, leaving ten historical candidates. This calculation
   makes no assertion about current partition membership, capacity or availability.
3. Reuse interface 3's array parser and CPU feature check with synthetic affinity
   data. Use the pinned admission observer in a private module namespace with
   an in-memory journal, synthetic job name and scheduler rows. Never invoke
   the submission script, its preview, a controller, live supervisor or guard.
4. Require a user hold on each unissued element, one node, one task, no
   requeue and at most one outstanding element. Bind synthetic startup,
   preflight, claim, result receipt and guard to one plan and attempt.
   Recompute full synthetic output hashes and recheck earlier successes.
   A verified return alone cannot advance the array. Require queue absence
   and one matching terminal allocation with zero restarts and
   `COMPLETED` / `0:0`.
5. Missing startup or final accounting withholds the successor. Failure,
   contradictory history, a lost hold, a changed checkpoint or a terminal
   result without a guarded return stops the rehearsal. No release is retried.
   The original `simulate` action keeps everything in memory.

## Reopen an interrupted simulation

Use `replay` for a [disk-backed monitor](../scripts/paper_monitor.py).
On first use, the monitor reserves a private directory and writes an attempt ID
before any simulated release. **Repeat the original selection to recover**,
even if the interpreter exited before printing a token. Keep periods in order.
The planner rechecks the [selection](../scripts/lib/paper_selection.py), source
pins, CPU evidence and earlier results. Reordering the same periods or changing
pins cannot silently start a replacement.

In Bash, the first command below pauses a new attempt after its first accounting
record. Omit the pause option to run through every group. The next command
automatically reconciles the existing attempt, and repeating it after completion
checks the same records without releasing work.

```bash
selection=(--node-table "$PAPER_NODE_TABLE" --variable thetao --model IPSL-CM6A-LR
           --scenario ssp245 --window 2050-2060 --resolution 0p05 --periods 07,whole,DJF)
python3 -IB scripts/ocean_pipeline.py replay "${selection[@]}" --pause-after accounted
python3 -IB scripts/ocean_pipeline.py replay "${selection[@]}"
```

If you have the printed `simulation.resume` token, you can additionally require
an exact match. Explicit resume refuses missing state.

```bash
python3 -IB scripts/ocean_pipeline.py replay "${selection[@]}" \
    --resume "${PAPER_REPLAY_TOKEN:?Use the synthetic token from this attempt}"
```

| Last durable event | Decision on reopening |
| --- | --- |
| `intent` | An issue may have occurred. Report the unconfirmed ID and withhold all further releases. |
| `released` | Acknowledge the outstanding ID once. An absent startup or job row cannot authorize another task. |
| `returned` | Recheck CPU, claim, guard, receipt and output. Wait for separate accounting. |
| `accounted` | Require the held tail, queue absence, matching successful allocation and verified return. Commit confirmation before selecting another group. |
| `verified` | Recheck the entire prefix and skip those calculations. Continue with one remaining element or report complete. |

The mock driver supplies a return and a separate scheduler row only for a
new release it witnesses. On resume it never fills missing evidence for
an outstanding element. The first three pause cases therefore stay
`withheld` in the CLI. Tests supply late events independently. A conflicting
job or node in a `PENDING` row stops the attempt, even if a later sample is
clean. A matching pending row still cannot establish success.

New fixtures use a private `cesm-paper-selection-<uid>-<digest>` directory
under the resolved local `/tmp`. The digest identifies variable, model,
scenario, window, grid and period set. A separate random token identifies
the attempt inside it. Missing, ambiguous or damaged records inside an
existing directory block progress. Completed fixtures remain for idempotent
replay. A different selection represents independent synthetic work.
The earlier flat pause format still requires an explicit token if there
is no new reservation. Older nested scratch runs have no automatic migration.

Temporary storage can expire. Loss of the entire directory is indistinguishable
from first use without a saved token. Keep fixtures out of release archives.
No token or synthetic replay grants replacement approval.

Each monitor poll takes a nonblocking local exclusive lock. The original
driver waits on that same exclusive lock to record the synthetic return
and the separate accounting row. A final read-only report also waits.
After acquiring the lock, the driver reloads the attempt, checks for a stop,
checks the entire record history and requires the expected group and phase.
It never retries a release. A live holder can delay a write until it leaves.
If the driver dies while waiting, a restart still needs independent evidence.

An immutable
identity binds the attempt, plan, array and ordered IDs. Each exclusive
record is synced and read back. A separately replaced index binds the
ordered filenames and their full SHA-256 digests. Missing or extra records,
a torn update, a redirected path or a stale identity block progress. A
witnessed conflict inside the attempt leaves a stop record. Reopening
cannot clear it. The mock queue derives holds from release records and
the terminal history comes from separate accounting records. This models
cooperative local clients and cannot detect rollback of the entire fixture
and all simulated scheduler evidence together.

## Step 3 and remaining evidence

The [workflow checks](../tests/test_paper_workflow.py) cover all inventory
routes, source integrity, interrupted replay and synthetic delivery. Before a
live trial, review the exact deployment bundle, worker bindings, per-stage
resources, node eligibility and real installation receipts. Confirm source
and trusted data coverage, decoded scientific equivalence, contributor masks,
catalogue counts and each derivative. Test interruption between final product
renames separately from staging failure. Verify cross-node durability and
approval consumption before enabling any live continuation or publication.

The [monitor checks](../tests/test_paper_monitor.py) cover interruptions,
late accounting, overlap, same-size damage, replay and contradictory history.
The [planner checks](../tests/test_ocean_pipeline.py) cover source pins and
selection. The isolated
process tests deliberately terminate a Python child before it can print a
token. Those children block further launches and network connections.
The in-process tests block external launches and connections throughout.
The [inventory checks](../tests/test_paper_products.py) read local Git objects,
including pilot revision `6fe074f`. The [navigation checks](../tests/test_repository_navigation.py)
inspect guide links and the local infographic contract without rendering.

No scheduler daemon, deployment, real installation receipt, live CPU placement,
cross-node lock or storage durability is tested. Scientific equivalence and
publication remain open. A monitor restart only reopens the same synthetic
attempt. Verified closure and separate one-time operator approval for a
replacement remain outside this interface. All live blocks stay in force.

OpenAI Codex prepared the planner, tests and technical note for Isaac
Brito-Morales. Scientific and release decisions remain with the research team.
