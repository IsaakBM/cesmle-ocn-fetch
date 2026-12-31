# Oxygen recovery validation · Step 18E.1

**29 December 2026 · Local assessment · Automated array blocked**

The pinned remaining-array controller can start another worker after an earlier
task failed before it recorded a claim. This occurred in a local replay with a
one-task throttle. Slurm timing on GRIT remains unknown. Keep production paused,
including group 8. No live stage, code correction or archive creation follows
from this assessment.

## Reproduce the local evidence

From the main CESM checkout, use a clean local shell, Python 3.9 or later,
the extracted private v3 kit with its sibling archive and the reviewed environment
checkout. Adjust the two input paths for a different local layout. The existing
[adapter tests](oxygen_compatibility.md) also need Bash and system utilities.
Use the normal macOS per-user temporary directory or local `/var/tmp`. Keep
credentials, private inventories, products and attempt logs out of Git.

```bash
export OXYGEN_TEST_KIT="$PWD/../cesmle-ocn-fetch-oxygen-pilot/cache/oxygen-operations-694c170534a9-recovery-v3/oxygen-rebuild-694c170534a9-recovery-v3"
export OXYGEN_TEST_LAUNCHERS="$PWD/../scientific-computing-environments/scripts"
python3 -EsB scripts/tools/test_oxygen_compatibility.py
(cd "$OXYGEN_TEST_LAUNCHERS/.." && python3 -EsB -m unittest discover -s tests)
python3 -IB scripts/tools/test_oxygen_validation.py -v
python3 -IB scripts/tools/oxygen_validation.py
```

| Local check | Python 3.9.6 | Python 3.14.6 |
| --- | --- | --- |
| Unchanged Step 18D adapter tests | 15 passed | 15 passed |
| Unchanged shared launcher tests | 27 passed | 27 passed |
| [Isolation, accounting and catalogue tests](../scripts/tools/test_oxygen_validation.py) | 18 passed | 18 passed |
| [Admission assessment](../scripts/tools/oxygen_validation.py) | **Exit 2** | **Exit 2** |

There were no skipped tests. The tests verify reproducibility, including the
unsafe outcomes. The last command reports those outcomes as JSON on stdout.
Exit 2 means an unsafe handoff, 1 means an invalid experiment and 0 would mean
no unsafe handoff observed in these cases. Never suppress an exit 2 in a
readiness check. The initial harness attempt rejected its own temporary state
permissions. The fixture now uses the pinned private-directory check for both
state directories. No production permissions changed.

### What the harness exercises

1. Verify the adapter before loading it, both launcher hashes, the local lock,
   archive, 45 operations entries, 17 worker entries, worker fingerprint and
   exact plan order. The worker digest excludes `plan.tsv` as the original
   packager does. Read verified bytes directly without extracting or editing code.
2. Create a new private local directory per experiment. Use a disposable home,
   private settings and state, empty command path and blocked subprocess creation.
   Reject command-line options, inherited scheduler or oxygen settings and
   redirected state. The only configurable paths identify read-only inputs.
3. Translate the frozen controller's synthetic request **as data** using
   the exact adapter. Discard the production script and arguments. Verify the
   launcher array specification, settings, diagnostic script identity and task
   context. Exercise a rejected allocation before controller admission.
4. Run the pinned `operations/remaining.py` task, including actual private
   checkpoint I/O, locking, plan authorization, accounting parser and halt logic.
   The injected services simulate storage, publication identity, resource checks,
   accounting and audit success. The internal apply boolean required by this
   function can reach only a list append. No rebuild entry point or publisher
   is loaded. No scientific dependencies, tasks, scheduler calls or publication
   receipts are needed. Dispose only of each synthetic fixture on exit.

This is an offline test boundary for the pinned code. It cannot be selected as
a live submission mode. It does not test OS isolation of arbitrary code, true
process death, scheduler latency, cross-node locks or successful Pixi activation.
The Step 18D suite separately exercises the unchanged wrappers, scheduler
stand-ins and lost reply. A lost reply leaves an unassigned intent with one
simulated request. The new tests verify that this intent cannot authorize a task.

### Failure evidence and decision

Synthetic array `501` uses `2,9,152%1`. Task 152 starts first and fails the
shared launcher's allocation check. Task 2 requests admission. The current
task's running row is always visible in these four cases. A later query by
task 9 can see the failed row if the controller has not already halted.

| First observation of task 152 | Marker for task 2 | First recorded halt |
| --- | --- | --- |
| FAILED, exit 1:0 | Blocked | Task 2 |
| Row missing, only task 2 visible | **Admitted** | Task 9 |
| Stale RUNNING | **Admitted** | Task 9 |
| RUNNING and COMPLETED 0:0 together | **Admitted** | Task 9 |

A separate interruption immediately before the claim write also allowed a
handoff. Interruption immediately after the durable claim left an unlocked
active record. The next task preserved that record and halted before accounting.
Empty, unrelated or truncated responses, command failure, timeout, nonzero
completion, visible failed terminal states and a conflict containing an explicit
failure all stopped admission. These are synthetic snapshots, not measurements
of the likelihood of any response on GRIT.

**Root cause.** In recovery-v3 `operations/remaining.py`, lines 218–232,
`check_accounting` requires at least one matching row and validates each
returned state. It cannot establish whether every earlier starter is accounted
for. An unclaimed failed task can be indistinguishable from an unstarted task.
An eventual halt cannot undo work that already crossed the gate.

**Decision needed before corrections.** Keep controller 07 blocked. Review the
external integration with the CESM and shared launcher owners. A candidate
design must bind starts, claims, failures and terminal outcomes to attempt,
plan, array, allocation and task identity. Serialize new admission against
durable evidence. Cover failures before Python, before any startup record and
after a claim, including lost nodes and conflicting scheduler evidence.
Unreconciled starts must stop new work. Distinguish genuinely concurrent workers
from lost claims. A wrapper that starts after preflight misses early failures.
A fixed sleep, index order and a throttle of one cannot prove safety. Require
new negative tests and separately authorized live evidence before reconsidering
automation. No particular change to either shared interface has been established
as necessary. The controller, adapter and launchers remain unchanged.

## Frozen identities

Code revisions and digests identify inputs independently of branch names.
The local Step 18B and 18D files were uncommitted at assessment. Preserve
these identities even if an external integration correction is later approved.

| Local item | Revision or SHA-256 |
| --- | --- |
| CESM main base | `2ac961f3e7ad305e317fc2f835d67a413b49428f` |
| Oxygen branch `codex/oxygen-correction-pilot` | `6fe074fe0e421b5c2d90e1610f48c5e0710f7a9b` |
| Corrected scientific reference | `e2641ae24cf44812210eb719ea8d71608de9773a` |
| Environment v1.0.0 | `2cd37d689d8ab00bfe74d7c7805b6a72cc8ee2f0` |
| Environment base for interface 2 | `d1a181fd76b8d0504ef55907478247ed7c3ef62d` |
| pixi.lock | `2fccb7e96f99ba3fd1e63c19c9204fbfa38c18c1073b2c8832d6291421734b5b` |
| submit_slurm.py | `4c33b68c276ae9172fe56dec4fe3e229d76373beb03d907eefa7ba0b0b9cc277` |
| run_slurm.py | `25889ec28b45ece51498370e190f5a52de40f3143680ab010c3d329c226c222d` |
| test_environment.py | `ff1c4f4572d456b56d22262fb117218e27f866d8c4c84d79c319bc201e9b8714` |
| oxygen_compatibility.py | `00b7e55b36f9d1b9b612730ccbfa30690044fab8a5ea51894f208809eed6aeb0` |
| test_oxygen_compatibility.py | `70a7de98e749befdc451f36248f77f2aa8b4799489921561ad9e169cbb0b95cc` |
| oxygen_compatibility.md | `663019cd02c3b71478b59b33f0a4c38289fcc36caba38b450ecee2f69eb73771` |
| recovery-v3 archive | `5cb24d68f38d2b892897064ba0c9e03bf3079ef7f97ff16b6469f8d39fffeb05` |
| OPS_SHA256SUMS | `ca13b09da936206eb21383deb874f98a94786580abebfcda1e192bbb7f6cda56` |
| SHA256SUMS | `7f5bba23780bdd1b04dae299f5496157adcdaa539a234168b6264b4fc8c29706` |
| Worker | `694c170534a94a373fa333aa3b9d44ff5c0808c6e678b83625ff707a8e23b4f6` |
| plan.tsv | `c2b2fd03b0b056123e85fbb58bbf391b706b6cf712b6e9213edfba38ec5109a9` |
| operations/remaining.py | `eefd297a4cba8c84df667c2cfdd7b62027b4ad45e861311a400592c576b71246` |
| Phase 5 review excerpt in kit | `edd9e9065a7b45ce63d092354b4e0a300153d12b22a7e062708679603f6b4fcb` |
| Original local Phase 5 review | `a7184ddb94268139882a9f2047d9366044e80d0a67a378f5669874d789faee6b` |
| Local Step 18C.2 report | `8f3477c925a6c7bbd03f6252c64b31c689dfb9bb173dff1dc15173518f799587` |
| oxygen_validation.py | `a080ff2a8bb5f80bf924671c23bf1fc530336d821c9342ed52ddd3cf8bb15801` |
| test_oxygen_validation.py | `4972484b7efe465640dcd6b8d3d25ed58d4549234dc8ffa2801bbc70c75f40f8` |

The following pins come from historical evidence and the verified kit. No
remote receipt or scientific file was reread during 18E.1.

| Historical object | SHA-256 |
| --- | --- |
| Original worker, group 8 | `9a7f8d093eaf885b082ade3ba32d5d6ab152feb0045a17671053f9b9151a94b0` |
| Original intent.json | `f5290ba72a847b2b300e8ec650e1695c280509b60d5b707afc0c360b43d028df` |
| Original workspace.json | `dff6a650283344b2d22aa74b9ec85ba4a7653ce96250b227ac805a5515930d8a` |
| Original validated.json | `c356c82c9eeefb8f6575fbb87d5011a1204b920ec03c77b6081be6ea2c6e38a9` |
| Visual capture 1371608, oxygen.npz | `cd1e1bced4743297c7439646e36d21cf092206ebc3c3329e3ec7526c002f1879` |
| rc3-2fccb7e96f99 receipt, Pixi 0.87.0 | `79f9081019fd57d2aa69f5afda8d560ad044a84d5ebe8d17b813a69ca410fafe` |
| Step 16 node audit, 1,219 files | `3a67dc3900925f09f617f3980457762ac7f3c60b323f09e809720bcf163bc441` |
| Step 18C.2 diagnostics, 36 files | `59b92895a71bd00965d6cb251d75e95455f9413397206322602cc946fc3d7e10` |

Keep Step 16 as the release placement evidence. Step 18C.2 demonstrated small
successful jobs 1377607 and 1377609_0,3 with nested failures. Step 15 job
1377219 checked prepared ensemble inputs at four depths. Neither established
upstream oxygen equivalence. Preserve failed HDF case 1366634 and the original
1366751 benchmark separately. The reported 56.07% saving is aggregate worker
time against the corrected reference across six clean pairs, including the
reverse-order IPSL repeat. No new performance inference follows.

## Conditions for future validation

Everything below is a design for separate approval. Use one SSH session through
`grit` per approved assessment where practical. Never use `/tmp` for Slurm.
Assign each attempt a fresh owner-only root with separate code snapshots,
settings, logs, synthetic state, candidates, checkpoints, transaction fixtures
and comparison reports. Retain failed attempts and checksum inventories privately.
Keep the real recovery directory, both kits, Phase 5, original workspace, archives,
scientific catalogue and older environments outside all writable namespaces.
Read only specifically authorized sources. Reject links or aliases crossing
that boundary. Do not spoof the registered home for a live controller.

### Capacity, integration and accounting · 18E.2–4

1. Verify current user and project limits, inode headroom, retention, purge and
   snapshot policy on shared home, BeeGFS, SB5 and any proposed archive. Check
   effective available bytes against the tightest applicable quota and physical
   free space. Unknown headroom blocks large runs. Historical free space does
   not establish a quota. Exercise private create, flush, reopen, cross-node
   identity, advisory locking, hard links, rename, interrupted rollback, cleanup,
   modes and inherited ACLs. Use an approved disposable area on each relevant
   filesystem outside discovery paths. Validate collaborator access explicitly.
2. Budget 224 GiB free scratch per active slot, plus separate controls, retained
   data and restart copies. Preserve 2 CPUs, 512 GiB and 48 hours per production
   worker, one node, one task and no requeue. Reserve the sum of overlapping
   staging sizes plus the worker's 32 GiB reserve and operational headroom.
   For group 8 alone, the historical estimate exceeds 64.63 + 32 GiB on SB5,
   before preservation. Account for each curated copy, retained old blocks,
   restore tests, logs, partial stages and growth. Recompute before each decision.
3. Reassess partition membership, the release audit, CPU, storage and capacity.
   Last candidates were hpc-01 and hpc-10. Retain oxygen exclusions 09, 11, 17,
   incompatible 13 and all unaudited or currently unsuitable nodes. Use
   `ocean-core`. Only after private staging approval, test the original adapter
   preview separately. It writes diagnostics and stops before live submission.
   A separate live diagnostic must have no production-capable command, worker
   path or apply option. Exercise one index, sparse indices at one slot and both
   nodes. Verify directory separation, task identity, pins, thread limits and
   actual restricted children including the restoration interpreter, Bash,
   Python libraries, CDO and NCO. Review any needed interface changes first.
4. For a separately approved failure experiment, assign roles by observed
   startup order under a private lock. Record full attempt identities and UTC
   times for startup, preflight, actual failed task exit, queue and accounting
   snapshots, claim, marker and halt. Require zero later handoffs after unresolved
   failure. Distinguish active concurrent claims. Test running and failed
   dependency predecessors with an explicit pending-job disposition. No automatic
   cancellation or retry. Live timing cannot disprove the offline counterexample.

## Scientific acceptance · 18E.5

Freeze input lists and hashes, worker, tools and comparison code **before**
running candidates. Keep archived comparisons, matched fresh pairs and independent
recalculations separate. Verify full readback after close and reopen. Reject
unreadable data, infinities, negative concentrations, unpaired masks or altered
support. Negative changes are meaningful.

Use 2006–2014 biogeochemical hindcast oxygen B on the GLORYS grid. GLORYS
thetao defines coastal support. Pair each model's historical oxygen H with its
future minus historical change D. Retain mol m⁻³ for native and quarter-degree
pairs. Convert model quantities once to mmol m⁻³ before combination with B.
Apply B × (H + D) / H when D < 0 and B < H, otherwise B + D, retaining all
existing guards. Preserve paired donors, top fills, distance-weighted coastal
fill, distance-weighted 1° to 0.25° transfer, bilinear 0.05° transfer and final
distance-weighted remap with coincident-centre support restoration.
Unsupported changes stay missing. Genuine zeros remain valid. Require zero
fallback substitutions and binary flags wherever defined.

Use CNRM-ESM2-1 and UKESM1-0-LL with r1i1p1f2, IPSL-CM6A-LR and
MPI-ESM1-2-HR/LR with r1i1p1f1. Unless specified otherwise, use SSP5-8.5,
2090–2100, all 50 depths and both output grids.

| Order | Matched comparison and required evidence |
| --- | --- |
| A | Existing synthetic fixtures for units, formula branches, invalid input, genuine zero, missing donors, coastal and top support, compression, flags, calendars and contributor counts. Keep original assertions. |
| B | Ecuador–Peru job 1365694. Verify 12 sources, archived outputs and fresh reference versus optimized runs. Evaluate 94°W–74°W and 19°S–3°N. Retain 2° model and 1° target buffers, exclude buffers and land from counts. Check both shallow IPSL exclusions at 25.21 m, MPI donors at 6.441 m and sole MPI-HR support near 5,275 m. |
| C | CNRM-ESM2-1, SSP1-2.6, February 2050–2060. Check 11 monthly samples, leap-year handling through 29 February 2060 and matched Phase 5 pairs. |
| D | UKESM1-0-LL, DJF, December 2089 through February 2100. Check 11 seasons, 33 samples, year assignment, weighting and paired outputs. Exercise ensemble period metadata with controlled fixtures for C and D. |
| E | One fresh full-size IPSL whole-window worker at one slot. Compare native, quarter, fine and restored coarse layers with verified retained equivalents. Check fills, HDF readback, chunking, provenance and resources. |
| F | Verify retained hashes before using the five read-only group 8 members. Rebuild private ensembles and masks, compare with verified job 1365755 and retained results. Independently recompute all 100 depth-by-grid coverage rows and statistics. |
| G | Only after discrepancy review and new approval, consider a fresh five-model group in a new private location. Never overwrite a failed comparison or repair original evidence. |

| Reference count | 0.05° | 0.25° |
| --- | ---: | ---: |
| Regional excluded member values | 7,773 | 320 |
| Regional wet cells losing members | 4,008 | 166 |
| Regional wet cells with zero / one contributor | 92 / 830 | 4 / 34 |
| Global wet cell-depths | 710,204,262 | 28,412,661 |
| Global wet cell-depths with zero / one contributor | 35,204 / 33,310 | 1,313 / 1,336 |

Count a wet location once per depth, without volume or area weighting. Use a
separate hindcast wet mask including leading top fills and the coincident coarse
centres. A dry cell has no contributors. On wet cells, zero contributors give
neither statistic and one gives only the mean. Use equally weighted valid members
and sample SD with divisor n − 1. Match every count bin from 0 to 5, per-model
support and all depth rows. The offline tests checked the two pinned reference
tables for internal consistency only.

### Comparison rules

Compare masks first. For finite numeric comparisons use absolute difference
≤ atol + rtol × absolute reference. Apply each rule only to its named comparison.

| Quantity | Criterion |
| --- | --- |
| Retained files, published-source identity and archives | Exact SHA-256 and existing identity rules |
| Member set, masks, wet domain, flags, counts, matched donors and nine Phase 5 diagnostics | Exact |
| Matched Phase 5 reference and candidate | Original raw array and coordinate bytes, dtypes, dimensions and variable attributes for all four stages, plus existing time checks |
| New cross-environment member comparisons | Exact agreement required initially. Stop and quantify any departure for human review. |
| Archived ensemble means and SD | atol 2e-5 mmol m⁻³, rtol 0 |
| Independent internal ensemble checks | atol 2e-5 mmol m⁻³, rtol 1e-6 |
| Native future minus historical oxygen | atol 1e-8 mol m⁻³, rtol 1e-6. Paired history exact. |
| Regional coordinate checks and strict time numerics | atol 1e-8 in original axis units, rtol 0 |
| Rebuild axes against hindcast centres | atol 1e-6 in axis units, rtol 0 |

Retain exact decoded date and period checks. Verify singleton time, start,
end and integer-day midpoint from the pinned date function, climatology
attribute, paired `time_bnds` units, proleptic Gregorian candidate calendar,
correct month or season attributes and no detached bounds. Compare provenance,
scale factor, support method, source paths and encoding separately. Record
CDO history, NCO annotation and compression changes explicitly. Do not silently
waive a failed comparison. Report counts, maxima, locations, layers and hashes
for each comparison and inspect representative maps before accepting science.

## Original group 8 verifier and disposable rehearsals · 18E.6

Build a dedicated reader after approval. Do not call the rebuild, publisher,
recovery, workspace or checkpoint creation entry points. Never use controller
03, 04, 07 or a published-only rehash to inspect retained validation. Open
existing inputs strictly read-only with no links or path redirection. Write
reports only to a separate private attempt. No locks, probe files, new receipts,
stage attempts or cleanup inside the protected trees.

1. Confirm exclusive review, no active writer, unexpected journal, receipt or
   competing path. Validate the three pinned files above, inner record hashes,
   original worker, group 8 context, job 1368228, scratch path, directory inode,
   owner, private mode and ready token. Preserve the old Phase 5 identity.
2. Verify all 14 source hashes and metadata including grid definitions. Check
   25 member-stage receipts and two ensemble receipts. Reconstruct each chain
   from the original contexts, stored dependencies and stage outputs. Compare
   the 43 retained NetCDFs using full SHA-256, exact names and stable pre/post
   fingerprints. Allow only the documented node-local device projection.
   Preserve inode, size, mtime and applicable ctime rules. Never rewrite a stamp.
3. Reopen every layer under the scientific rules above. Reconstruct all 38
   target keys and content digests, including separate destinations sharing one
   source. Match the original validation coverage and the pinned trial tables.
   Hash all 32 pre-existing products against intent and confirm all six absences
   through stable parent listings. Stop on a transient or ambiguous lookup.
4. Preserve the exceptional accounting rule for 1366751 alone. Require successful
   duplicate-aware live query, uniquely successful row or, only on empty success,
   pinned archive, preflight, summary, six receipts and 24 comparisons, no queued
   pilot and unique successful live control 1371608. No general fallback for
   group 8, new tasks, failed queries, stale or conflicting records.
5. In **disposable fixtures only**, interrupt after delta, addition, raw remap,
   restoration, member provenance and before ensemble completion. Resume across
   nodes and compare with an uninterrupted control. Reject wrong inputs, receipt,
   worker, token, inode, hash, missing original-style stage and duplicate task.
   Permit at most one fresh-process replay for the typed isolated fine-grid HDF
   read failure after full validation of unchanged inputs and pristine remap.
   Stop on repeat error, write, sync, close, decoding or validation failure.
6. Rehearse a synthetic 32-present, six-absent transaction. Interrupt staging,
   switching, receipt creation and cleanup. Demand exact pre-receipt rollback,
   verified post-receipt completion and idempotent recheck. Stop on outside
   changes. Individual renames are atomic. Keep readers and writers quiescent
   across the entire group switch.

## Preserve the original catalogue before replacement · 18E.7

**No preservation copy exists by virtue of this assessment.** Obtain separate
approval of scope, storage destination, retention, access and restore authority.
Prefer a protected institutional snapshot with tested recovery or a verified
independent archive outside active discovery and scratch cleanup. Preserve the
whole generation first. If quota prevents it, review an explicit group-by-group
exception before any replacement. Publisher rollback links disappear on success.
Hard links alone share content and cannot protect against in-place changes.

The harness derived 153 groups × 38 distinct relative paths from the original
target function. In plan order, sorted by key within each group, the checkpoint
digest of JSON rows `[index, key, relative_posix_path]` is
`dad1a1ab2224da91b42ac22ddeb50810884b9b127649bac0017489b1c0e5f545`.
This identifies names only. Step 18C.1 previously observed 288 whole-window,
600 seasonal and 1,800 monthly files, about 1.88 TiB across 2,688 paths.
The implied 3,126 absences need current confirmation.

1. Quiesce writers. Enumerate all 5,814 keys and check unexpected competing files,
   symlinks, aliases, transaction sidecars and lookup errors. Record a generation
   ID, UTC inventory time, code and plan hashes, storage identity, reason,
   relative and absolute path, group, model and realization where applicable,
   scenario, window, period, grid, product family and explicit present/absent
   status. Bind each row to its restore path. Never infer absence from a failed
   read. Check for changes before and after hashing and again before replacement.
2. For each present path record bytes, SHA-256, identity, mtime in nanoseconds,
   owner, group, mode, ACLs, relevant extended attributes, archive object or
   snapshot ID, independent verification state and timestamp. For an absence
   retain explicit absence evidence and no content object. Capture required
   directory metadata. Keep the manifest, its checksum, restore instructions
   and verification record independently accessible outside the active checkout.
3. Protect the archive against overwrite. Reconcile exact path sets and every
   content hash from the preservation destination. Verify it is excluded from
   member and downstream discovery. Record quota consumed and retention expiry.
4. Restore all original group 8 files to a new empty private root. Confirm
   32 byte-identical files, original metadata and access, and absent keys
   `0p05/model_count`, `0p05/wet`, `0p25/model_count`, `0p25/model_mean`,
   `0p25/model_sd`, `0p25/wet`. Reopen and compare restored scientific data
   with their original generation. Sample other temporal and product families
   too. A restored copy has a new identity and cannot silently replace a file
   bound to a historical intent. Stop and review any mismatch.
5. Obtain explicit acceptance of preservation and restore evidence before
   considering publication. Inventory GeoTIFF, Parquet and viewer generations
   separately before downstream replacement. The 18E.8 review must distinguish
   group 8 promotion, measured expansion and remaining-array automation.
   Each needs separate authorization and Isaac's manual production submission.

OpenAI Codex prepared this local harness, tests and validation design for
Isaac Brito-Morales. Scientific acceptance, preservation and live work remain
subject to human review.
