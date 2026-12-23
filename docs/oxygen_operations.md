# Oxygen operations after maintenance

This kit contains the pinned oxygen rebuild and separate operating tools. The transfer script runs on the Mac. Use one existing GRIT shell for the remaining commands. No GitHub push, repository pull or change of branch is needed. Commands containing `sbatch` or `--submit` are manual operator actions. No job submits child jobs.

## 1. Check storage and install the private kit

In an existing GRIT shell, check the mounts separately. A timeout or an empty product tree is a reason to pause. Confirm the project quota, the time remaining on the login allocation and the absence of competing oxygen writers. Avoid hpc-09, hpc-11 and hpc-17. A successful check on one host cannot establish the health of a different node.

```bash
hostname
timeout 20 df -hT /home/SB5
timeout 20 df -hT "/home/hpc-scratch/$USER"
timeout 20 ls -ld /home/SB5/{reanalysis,ipcc_esgf,downscaled,ocean_downscaling_products/future}
```

On the **Mac**, from the operations delivery folder, run the first command to verify the archive offline. Add the second command only when ready for a single SSH transfer. The installer checks hashes, uses a new owner-only directory and refuses to overwrite an existing kit.

```bash
bash 02_prepare_production.sh
bash 02_prepare_production.sh --transfer
```

Back on **GRIT**, use the Python environment with netCDF4, NumPy, SciPy, xarray, Bash 5, rsync and CDO. Keep the completed Phase 5 directory intact. Inspect Slurm node state, CPUs and memory in the check output. Each rebuild task requests 512 GiB and two CPUs. Verify quota, permission to create hard links beside destination files, shared locks, rename semantics and group access before permitting replacement. No automated check reserves storage.

```bash
cd ~/oxygen-rebuild-9a7f8d093eaf-remaining-v1
bash 01_check_grit.sh
bash 03_submit_validation.sh
```

The last command prints a preview. The preflight checks the pinned rebuild bundle, matching candidate workers and the required Phase 5 results, accounting for 1366751, storage paths and available capacity. It cannot establish the cause of the earlier timeouts. Preserve the original preflight, summary and checkpoints. Open [the rebuild procedure](oxygen_rebuild.md) for the full recovery contract.

## 2. Validate the reference case and save the old comparison

After reviewing resources, submit index 8 only. This is the SSP5-8.5 whole window for 2090–2100. It validates all five members and both grids while retaining private results on BeeGFS. No live products change.

```bash
bash 03_submit_validation.sh --reviewed --submit
```

Check progress from the same shell. Omit `--live` to read receipts only. Run the verification after the array task finishes. It compares every depth's wet support histogram with global trial 1365755.

```bash
bash 05_check_progress.sh --live
bash 06_validate_production.sh 8
```

**Before promotion**, save the original, hindcast and corrected comparison. Use a fresh output directory. This reader checks hashes and requires the old ensemble still to be available. Wait for a successful capture and inspect the result before replacing the old files.

```bash
sbatch operations/operations.slurm.sh figures capture "$HOME/o2-before-008" --index 8
```

Render the resulting NPZ locally with Matplotlib. In the unpacked bundle directory use

```bash
python3 -B operations/figures.py render ./o2-figures --input ./oxygen.npz
python3 -B operations/figures.py summary ./o2-history
```

The two sections are cosine-weighted means across 0–2°S and 20–22°S, at native longitudes between 100°W and 68°W. White contours at 50 and 100 mmol/m³ describe low oxygen for comparison. Neither contour defines a universal biological threshold. The global maps sample every tenth fine cell at the levels nearest 0, 100, 300 and 500 m. The separate support mask distinguishes dry cells from wet cells with no contributing model. The historical holdout compares an unchanged baseline, flooring and limited decline. Check the independent-observation limitations in the project documentation before drawing conclusions about accuracy.

## 3. Replace approved oxygen groups

Stop competing writers and readers for the relevant groups. Each file switch is atomic. The group is recoverable across interruptions but may be temporarily mixed. Promotion has no permanent backup after verification. Run the preview first, then issue the explicit replacement command only after approval.

```bash
bash 04_submit_rebuild.sh 8 --apply
bash 04_submit_rebuild.sh 8 --apply --reviewed --submit
```

After completion verify all hashes. This reads large files, so use an appropriate allocation.

```bash
bash 06_validate_production.sh 8 --rehash
```

### One submission for the remaining 152 groups

Use this route after capturing and reviewing the comparison, promoting group 8
separately and verifying its production files. The earlier installation at
`~/oxygen-rebuild-9a7f8d093eaf` can finish those steps. Install the new kit
alongside it using section 1. Both versions use the same scientific worker
digest and shared receipts under `~/.oxygen-rebuild`. Keep the original kit
and logs. Use only one launcher at a time.

From the new kit on GRIT, preview the plan and inspect capacity for the
intended concurrency. One slot is the default. Two slots require enough
memory, CPU, storage, quota and I/O capacity for two simultaneous groups.
Keep other oxygen writers and affected readers paused during replacement.

```bash
cd ~/oxygen-rebuild-9a7f8d093eaf-remaining-v1
bash 01_check_grit.sh --slots 2
bash 07_submit_remaining.sh --slots 2
```

The initial preview selects `0-7,9-152%2`. Slurm chooses the execution order.
The launch excludes group 8 permanently, skips verified publications and
refuses unresolved journals or retained workspaces. A validation-only receipt
cannot authorize a production launch. The operator confirms the visual review,
quota, capacity and exclusive access with `--reviewed`. Only after approval,
issue the following command once.

```bash
bash 07_submit_remaining.sh --slots 2 --apply --reviewed --submit
```

This calls `sbatch` once. Record the array ID. Each task has its own 48-hour
limit, two CPUs and 512 GiB. The array throttle and worker locks both limit
concurrency. The first allocated task rehashes all 38 published reference files
before any new group starts. Each task checks the pinned plan, accounting,
storage and worker allocation, then uses the existing five-model processing,
validation and journaled replacement. After publication it rehashes all 38 files.
The jobs continue after logout. Monitor from the new kit with

```bash
bash 05_check_progress.sh --live
```

The report shows overall publication counts, array checks, outstanding claims,
retained scratch and the recorded slot count. Review the individual
`o2-rebuild-<array>-<index>.log` files if a claim remains after its job exits.
A stopped array can still have tasks in Slurm. Already admitted workers can
finish safely. Later tasks refuse to start processing. The launcher never
cancels jobs, submits child jobs or retries a lost submission response.

### Recovery and smaller manual batches

If submission is uncertain, check `squeue` and `sacct` before doing anything else.
After a failure, wait for the old array to leave the queue and investigate the
first error and any remaining claims. Preserve all state. Use the manual
launcher below to recover each interrupted group separately with the same
worker digest and `--apply`. This includes interrupted cleanup. Verify the
recovered group's publication before resuming. A bad receipt, changed output
or hash mismatch needs investigation before proceeding.

Preview the remaining set again. After review, append `--resume` to the full
launch command. This creates one new array for eligible unfinished groups.
The launcher checks prior receipt hashes and rechecks publications interrupted
before final verification on the first compute allocation. Verify 153 published
groups and resolve any outstanding errors before downstream exports. If site
limits prevent one array, use the smaller manual batches below.

For manual batches, start sequentially. A short two-slot trial can follow after checking I/O and capacity. The following examples are previews only. Separate batches do not overlap. Do not run the same index a second time unless recovering. The manual submission wrapper caps each batch at 12 groups, uses one slot by default and accepts at most two. It checks for another active oxygen array. The worker enforces the locks.

```bash
bash 04_submit_rebuild.sh 0-1 --apply
bash 04_submit_rebuild.sh 2-3 --slots 2 --apply
bash 05_check_progress.sh --live --slots 2
```

Use the plan to cover 0–7, then 9–44 and 45–152. Run each approved preview with `--reviewed --submit` appended. Confirm the printed job ID before leaving. A missing response requires a queue check before any retry. Resume retained indices separately with the same mode and digest. Keep a group with a publishing journal isolated and resume with explicit `--apply` to recover. Never delete private scratch pointers, journals, original climatologies or staged links by hand. The worker removes its verified workspace after successful promotion. Progress estimates use the median observed time of published tasks, exclude queue time and exports, and may change considerably between periods. Confirm 153 published groups and rehash in small batches before release.

## 4. Independent audits

Run only when storage responds normally and there is capacity. Schedule one small check first. Choose fresh output directories and avoid reading a group while it is being switched. Exit code 2 indicates unresolved checks or invalid arguments. Consult the output and logs rather than interpreting unavailable data as deleted.

```bash
sbatch operations/operations.slurm.sh chlorophyll 8 "$HOME/chl-check-008" --exports
sbatch operations/operations.slurm.sh time_audit scan "$HOME/time-check"
```

Chlorophyll accepts any explicit indices, including 0–8 for the nine whole windows. Review independent JSON files for the UKESM native delta, fine and coarse products. The audit uses the configured floor of 1e-12 in source units, unchanged finite floored cases and the inclusive 0.01–100 factor bounds. The kg/m³ to mg/m³ conversion is reported for absolute concentrations. A common unit factor cancels in a log ratio. No correction is applied. The audit compares the curated and downscaled UKESM fields and masks, the other four contributors, and recomputed statistics. The optional export pass reads available matching depth NetCDFs, GeoTIFFs and fine viewer samples. An unlisted derivative has not been verified. Check the recorded paths. A native failure can coexist with an ensemble pass. Render complete grid reports with `python3 -B operations/figures.py chlorophyll ./chl-plots --input ./chl-check-008`.

The time scan covers 11 configured future variables, including derived current speed in the curated tree, across all 153 groups and both grids. It checks filenames, time coordinates, climatology bounds, monthly and season-year metadata and sample counts. It does not recompute monthly source coverage. Missing directories are inventory observations. Review whether each combination was intended, especially derived fields and legacy whole windows. Use `--variables o2 chl` for a shorter first pass.

For a confirmed header-only error, supply a distinct canonical reference of the same month or season with independently verified selection. The repair creates a **private candidate only**, compares every scientific variable before accepting it and refuses contradictory metadata or ambiguous bounds. Never infer source dates solely from a filename. No whole-window repair is attempted.

```bash
sbatch operations/operations.slurm.sh time_audit repair "$SOURCE" "$REFERENCE" "$HOME/time-candidate" 2090-2100
```

## 5. Regenerate selected downstream products

Inspect the plan first. Each row lists a possible source and family, not an instruction to expand the entire catalogue. Select only published oxygen products needed for the release. Never use a previous oxygen export as a corrected input.

```bash
python3 -B operations/exports.py plan 8
sbatch operations/operations.slurm.sh exports stage 8 0p05/model_mean depths \
  "/home/hpc-scratch/$USER/o2-008-mean-depths" --formats tif parquet viewer cog
```

Choose one source and family at a time. Confirm the private output location and quota first. Use `bydepth` for all native levels and optional CSV, `depths` for levels through 600 m, or `layers` and `pelagic` for the existing aggregations. The viewer options apply to fine whole-window layers and bounded depths, excluding counts. Avoid interpreting a depth-bin average of counts as an integer number of models. Use native counts with the matching wet mask.

The export environment needs pandas, GDAL tools and Python bindings, NCO and PyArrow for Parquet. The private task selects its single source via an exact receipt path. This avoids the older variable filter's path ambiguity. The packaged CSV writer uses 17 significant digits to preserve float values under the existing round-trip test. The COG manifest checks use the selected subset sizes. Raster, COG and tabular values are checked against the staged NetCDFs.

Review `verified.json`, `destinations.csv` and per-step logs. Keep the verified source and stage together. **These are private review outputs.** Shared catalogue publication remains separate. Staged paths, sidecars and subset manifests require reconciliation against the live catalogue before replacement. Do not copy a subset manifest over a full catalogue. No viewer upload or public distribution is performed.

## Planned follow-up after oxygen

Finish and validate the oxygen rebuild first. Then integrate product organization
and delivery into the pipeline. The current export command stages private
candidates only.

- Use verified NetCDF outputs and publication records to identify missing or
  outdated files. Start with oxygen and preserve unrelated products.
- Keep individual depths through 600 m and the 14 thickness-weighted layers.
  Produce NetCDF, GeoTIFF and Parquet for each applicable product. Generate
  Cloud Optimized GeoTIFFs (COGs) for the Shiny app's existing viewer subset.
- Deprecate `pelagic` in the active plan, runners and documentation. Retain
  existing files pending a separate dependency review and cleanup decision.
- Run with bounded parallelism, verified checkpoints and one progress command.
  Compare exported values, masks, coordinates and period labels against the
  source within each format's precision before replacing files. Merge validated
  entries into the full manifests and preserve unrelated entries.

## Final repository review for the data paper

After validating oxygen and automating delivery, prepare a reproducible release
of the full pipeline.

- Refresh the [code inventory](code_lifecycle_inventory_2026-09-12.md) and
  [lifecycle audit](code_lifecycle_audit_2026-09-12.md). Check scripts, Slurm
  runners, pilots and deprecated code against active workflows, tests, package
  builders and the methods and figures cited in the paper.
- Review local and remote branches and linked worktrees for unique commits,
  uncommitted work and locally stored assets. Identify what to integrate,
  archive or remove. Review the removal list before deleting anything.
- Remove superseded entry points and update the README with the supported
  workflow, dependencies, input sources, configuration and expected outputs.
  Preserve the code and provenance needed to reproduce the published results.
- From a clean checkout, run the tests and reproduce a representative case
  through export. Compare it with the validated products, then tag the exact
  revision cited by the paper. Follow the
  [release guide](pipeline_validation_and_release.md).

## Local regression and packaging

Run these commands in the linked worktree with the local scientific dependencies on PATH. Assembly requires the cached historical ensemble scores and global trial coverage CSVs. Use a new destination. The kit verifies the validated rebuild digest and includes its own operations checksum list.

```bash
python3 -B scripts/tools/oxygen_pilot/operations/test_remaining.py -v
O2_EXPORT_TESTS=yes python3 -B scripts/tools/oxygen_pilot/operations/test_operations.py -v
python3 -B scripts/tools/oxygen_pilot/operations/assemble.py ./cache/oxygen-operations-NEW
```
