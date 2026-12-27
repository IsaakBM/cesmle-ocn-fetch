# Production oxygen rebuild

This is a local preparation for operator-run Slurm arrays. Generating the plan or bundle makes no cluster connection. There is no submission loop. Use the private bundle, never a production checkout or a Git pull on GRIT.

## Scope

The plan has 153 independent groups. Each group processes CNRM-ESM2-1, IPSL-CM6A-LR, MPI-ESM1-2-HR, MPI-ESM1-2-LR and UKESM1-0-LL sequentially, keeping all 50 depths. Scenarios are SSP1-2.6, SSP2-4.5 and SSP5-8.5. Windows are 2030–2040, 2050–2060 and 2090–2100 relative to 2006–2014.

| Array indices | Products | Groups |
|---|---|---:|
| 0–8 | Whole windows | 9 |
| 9–44 | DJF, MAM, JJA, SON | 36 |
| 45–152 | January through December | 108 |

See `plan.tsv` or run `python3 -B rebuild.py plan` in the bundle. Indices specify groups, not execution order. Submit separate batches if order matters.

Each group targets 38 oxygen NetCDF paths under `/home/SB5`. There are ten paired model deltas under `ipcc_esgf/monthly_1deg`, ten members under `downscaled`, ten curated copies plus six statistics under `ocean_downscaling_products/future`, and two hindcast wet masks under `ocean_downscaling_support`. Masks are three-dimensional and kept outside member discovery. Existing canonical files are replaced, missing ones created. Original downloads, climatologies, hindcast, GLORYS and other variables remain inputs or outside the job.

The worker uses the Phase 5 candidate with paired shallow donors, unchanged coastal filling, limited fractional decline and exclusion of unsourced changes. The hindcast supplies oxygen, GLORYS thetao supplies the coastal mask. See [support decisions](oxygen_support_pilot.md) and [Phase 5](oxygen_phase5.md).

## Local preparation

From the oxygen worktree use the project Python environment with NumPy, netCDF4, xarray and SciPy, Bash 5, CDO, rsync and Git. Packaging uses local Git history for the frozen reference. Choose a fresh directory for each package.

```bash
umask 077
python3 -B scripts/tools/oxygen_pilot/rebuild.py plan
python3 -B scripts/tools/oxygen_pilot/rebuild.py package "$PWD/cache/oxygen-rebuild-NEW"
```

Record the printed `O2_BUNDLE_SHA256` independently. The prepared bundle also includes a file checksum list and plan. Copy the complete directory, including `reference` and `candidate`, under the operator's home as an owner-only directory named `oxygen-rebuild-*` when deployment is authorized. The manual production entry point is `rebuild.slurm.sh`. The [operations kit](oxygen_operations.md) also derives a guarded single-array launcher for the remaining 152 groups from this script. Use its operator wrapper after publishing and checking group 8. The bundled Phase 5 launcher is retained for fingerprinting.

## First cluster check when authorized

Verify queue, node health, accounting, project quota, the BeeGFS mount and SB5 paths first. Confirm no other pipeline is writing oxygen and pause consumers during replacement. Check that the operator can create sibling files and hard links, and that shared locks and renames work across the chosen nodes. Verify group access on newly staged products. Unix permission bits are copied for replacements. Ownership and special ACLs are not cloned. Validation-only runs do not probe destination writes.

The runner requires job 1366751 to show COMPLETED with exit code 0:0, the pinned preflight under `~/oxygen-phase5-d36df05.kyU6TXde`, matching candidate and restart code, six consistent result and checkpoint records, and 24 nonempty comparisons with matching fill diagnostics. An email alone cannot satisfy this check. Keep that private pilot directory intact. Stop on an accounting outage or inconsistency.

### Recovery after maintenance

Prefer a unique live success from Slurm. A successful query with no row for
1366751 can use the archived result only for this pilot and its exact preflight.
Require a live completed accounting control (1371608), no active pilot, the
pinned summary and all six pinned case receipts. A failed query, conflicting
rows or mismatched evidence stops processing. The packaged
`phase5-1366751.txt` contains lines 1, 6–11 and 16–24 of the pre-maintenance
review `cache/oxygen-phase5-d36df05/review.Z4gPBHXW` with source SHA-256
`a7184ddb94268139882a9f2047d9366044e80d0a67a378f5669874d789faee6b`.

Use the [operations kit](oxygen_operations.md) to recover job 1368228,
group 8 only. It verifies the original intent, workspace and validation by
digest, reconstructs the old stage keys and requires every stage to exist.
Both grids must pass validation again with identical coverage and all 38
output hashes. Keep the original receipts unchanged. Approval to apply is
still required. The following validation example is for fresh runs only.

The following commands are for the operator on GRIT **after** transfer and scheduling approval, from the private bundle directory. Replace the placeholder with the independently recorded digest. Run one validation-only group first. Index 8 matches the earlier global SSP5-8.5 trial for 2090–2100. Omitting the array override selects group 0.

```bash
export O2_BUNDLE_SHA256='<digest from local packaging>'
sha256sum -c SHA256SUMS && sbatch --export=ALL --array=8-8%1 rebuild.slurm.sh
```

The launcher requests 2 CPUs, 512 GiB and 48 hours per task, excludes hpc-09, hpc-11 and hpc-17, and disables automatic requeue. These conservative pilot settings require review after measuring the complete group. A task checks for at least 224 GiB free on user BeeGFS scratch at entry. Capacity is checked, never reserved. Allow headroom for both tasks if increasing concurrency. No production files are staged until explicit promotion.

Use `python3 -B rebuild.py status` for receipt summaries and inspect `o2-rebuild-<array>_<index>.log`. Status reads saved records only. A started group may be running or interrupted. For group 8 inspect `~/.oxygen-rebuild/group-008/validated.json`. Its record contains per-model timings and diagnostics, and per-depth histograms of wet cells with 0 through 5 contributors. Compare to global trial 1365755 using the same inputs. The earlier fine and coarse grids had respectively 35,204 and 1,313 unsupported wet cell-depths, and 33,310 and 1,336 single contributors. Investigate differences before replacement.

## Promotion and restart

For fresh runs, promote the same group from the same bundle and shell with the same digest only after review and explicit production approval. For the retained group 8, use the recovery kit as described above.

```bash
sbatch --export=ALL --array=8-8%1 rebuild.slurm.sh --apply
```

Inspect its published receipt, permissions, timing, coverage and storage before expanding. Other groups may run directly with `--apply`, which still computes and validates the entire group first. Use disjoint ranges, starting with the remaining whole windows 0–7, then small seasonal and monthly batches. Use `%1` by default. A measured two-group run requires both `%2` on the array and `--slots 2` after the script name. Shared per-user locks reject duplicate groups and more than two concurrent workers. Manual runs allow at most two retained workspaces. The remaining array launcher
can use three or four slots after a separate capacity review. It permits one
workspace per slot at these higher settings. Use the [operations guide](oxygen_operations.md)
for resource requirements and recovery of retained groups. Validation-only arrays are limited to the slot count. Do not mix concurrency settings across arrays.

- State lives under `~/.oxygen-rebuild/group-NNN` across Slurm IDs. Each attempt gets separate logs. The workspace pointer identifies private BeeGFS scratch with a pilot-style name. Keep failed workspaces and receipts together.
- Reissue the same index, bundle, digest and mode after checking for active tasks. Input fingerprints, code, file identities and SHA-256 checks must still match. Only the device number may differ across nodes. Checkpoint paths, inodes, sizes, modification and change times, and full content hashes must agree. Device identity stays strict while reading a file. Destination comparisons retain their existing hard-link exception for change time. Changed, missing or corrupt checkpoints require investigation. Never clear state just to force a retry.
- All five members and both ensembles must pass before staging. Checks cover paired native differences and history, dimensions, units, coordinates, named periods and bounds, oxygen support and binary flags, matching coarse centres, wet masks, counts, means and sample SD. Zero contributors yield no statistics, one supplies a mean only. Independent statistics are recomputed per layer. The low-level bounded native-read retry remains unchanged.
- The publisher checks destination snapshots and free space for all staged copies plus 32 GiB. It creates same-directory stage files and temporary hard links to old files, checks hashes, then switches one file at a time. Each replacement is atomic at the file level. Readers could see a mixed group during a switch. Quiesce competing readers and writers.
- On an error the journal supports rollback. After abrupt termination during publication, keep consumers paused and rerun the same index with `--apply` to recover before continuing. If a published receipt exists, verified new files are retained and cleanup finishes. Unexpected external changes stop recovery. Never remove sidecars or journals by hand. There is no permanent second copy after successful publication.
- The final receipt records all 38 hashes. A repeat verifies published files and inputs before skipping. Only the checked workspace is removed after success. Check all 153 receipts and resolve remaining journals before considering the NetCDF rebuild complete.

## Release boundary

Each report lists 16 curated NetCDF sources under `pending_exports`. Rebuild and validate dependent depth products, rasters and tabular exports separately before release. Older oxygen exports remain unsuitable for planning. Chlorophyll QC is a separate investigation.

## Local regression checks

From the worktree with the dependencies above on PATH, run

```bash
(cd scripts/tools/oxygen_pilot && python3 -B -m unittest test_rebuild test_recovery test_phase5 test_phase5_restart investigate_phase5_hdf)
python3 -B scripts/tools/test_ensemble_climatology.py
```

The offline tests use temporary files and small grids. They do not exercise the site's Slurm configuration, mount behavior, quota, full-size runtime or production data.
