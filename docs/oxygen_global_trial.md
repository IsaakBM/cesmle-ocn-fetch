# Isolated global oxygen trial

**GRIT job 1365755 completed successfully on 21 December 2026 UTC.** The integrated worker at `e2641ae24cf44812210eb719ea8d71608de9773a` had passed the Ecuador–Peru comparison in job 1365694. This global trial measured resource use and model coverage for the same whole-window case. It read production inputs and wrote only private trial products and diagnostics.

The archived launcher and driver preserve the original hpc-11 and `/dev/shm` settings. The driver requires a private checkout pinned to the original worker. For the later restartable pilot on BeeGFS, see [Phase 5](oxygen_phase5.md).

## Fixed scope

The model change is SSP5-8.5 for 2090–2100 minus historical 2006–2014. Each model uses its existing 1° climatologies and regenerates paired change and historical oxygen. The trusted baseline is 2006–2014 biogeochemical hindcast oxygen on the GLORYS grid. GLORYS thetao supplies the coastal mask. All 50 levels are retained. The five members run sequentially.

| Model | Realization |
|---|---|
| CNRM-ESM2-1 | r1i1p1f2 |
| IPSL-CM6A-LR | r1i1p1f1 |
| MPI-ESM1-2-HR | r1i1p1f1 |
| MPI-ESM1-2-LR | r1i1p1f1 |
| UKESM1-0-LL | r1i1p1f2 |

The harness calls the same delta, coastal filling and ensemble workers as the regional pilot. Distance-weighted remapping to 0.25° precedes bilinear transfer to 0.05° and the final distance-weighted remap to 0.25°. The limited fractional decline method, shallow fills and missing-change exclusion are unchanged. The trial excludes monthly and seasonal runs, other variables, scenarios and windows.

## Recorded results

The five models completed in 4 h 9 min 9 s. The worker verified SHA-256 checksums for 18 NetCDF files totaling 47,035,881,128 bytes. All five models reported zero substitutions for changes without a donor.

| Wet cells counted across all 50 depths | 0.05° | 0.25° |
|---|---:|---:|
| Total | 710,204,262 | 28,412,661 |
| Exactly one contributor | 33,310 | 1,336 |
| No contributors | 35,204 | 1,313 |

Each wet cell counts once per depth, without area or volume weighting. These results apply only to the scenario, window and worker revision above. The trial checked internal consistency. It did not establish observational accuracy or test the later Phase 5 optimizations.

## Original configuration

The private GRIT checkout was `/home/ibrito/oxygen-global-e2641ae.K4K9a0wv`. It had no Git remote. Its tracked worker files matched the pinned revision. The trial scripts were separate additions. The saved `preflight.json` pins the scripts, grid definition hashes, source paths, byte sizes, modification times and dimensions. Its SHA-256 is `e3b524952658a95968053bbc59961072542a54a4657151066db35800ba47ae29`. The 12 inputs total 6,852,713,559 bytes and their inventories match the regional run. The metadata check does not read or hash the full scientific arrays.

All 12 tasks of seasonal array 1365180 had finished successfully. The trial requested two CPUs and 512 GiB on hpc-11 for up to five days. Slurm reported a batch MaxRSS of 133.0 GiB. The largest scratch sample after a model was 66.7 GiB. These samples do not establish the combined peak for memory and scratch.

The fine grid has 7,200 × 3,601 centres and the coarse grid has 1,440 × 721. One fine-grid float64 field across 50 levels is about 9.66 GiB.

- Temporary work uses a private directory in node-local `/dev/shm`. The job requires 224 GiB free there before staging. This is memory-backed and shares the 512 GiB allocation with computation. Node-local availability must be checked inside the job. The driver removes each model's large intermediates after its checks.
- The two grids and all 12 source files are staged once. All computation runs on local scratch. Only after validation does the worker create an owner-only, uniquely named `/home/SB5/tmp/oxygen-global-<job>-<random>` directory, separate from the production tree. The worker checks for 160 GiB free at startup and verifies copy space again before copying. Treat this location as temporary project storage.
- The private checkout keeps logs, coverage tables and a report under `trial-<job>`. Check the report for the exact results directory. Only accept a run with Slurm success, a matching job ID in both COMPLETE files and verified checksums. An interrupted run can leave partial files. Never use a partial directory as input.

## Offline tests and validation

The offline test is `python3 -B scripts/tools/oxygen_pilot/test_global_trial.py` with Python 3.10+, Bash 5, CDO, rsync, netCDF4, pandas, NumPy and xarray. It uses tiny synthetic inputs and no Slurm commands. It checks the queue guard, the five-model workflow, missing changes, genuine zero changes, zero/one/five contributors, both resolutions and all 18 copies.

The original preflight checked input metadata, worker revision, queue, storage and dependencies. The Slurm launcher required a dedicated allocation and an unchanged manifest. The harness and launcher hashes match the archived preflight for job 1365755.

For each resolution, inspect the five corrected NetCDFs, mean, sample SD, valid-member count and separate wet-domain mask. The wet domain is hindcast oxygen coverage including leading top fills, sampled at the coincident native centres for the coarse grid. Use it alongside counts to distinguish dry cells from unsupported wet cells. The driver independently checks the limited decline equation on the fine grid, coarse centre coverage, date bounds, flags and both grids’ ensemble statistics. The coverage tables report wet cells, missing member contributions and counts from zero through five by depth. A single contributor has a mean and no sample SD. Zero contributors have neither. Regional exclusion counts are not global targets.
