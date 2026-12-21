# Which oxygen projections have model support?

**Exclude a model where the worker cannot find a change. Keep genuine zero changes.** At 5,275 m the [previous calculation](oxygen_regional_results.md) counted five models in every wet cell. After exclusion, none of these cells has two models. Reporting a sample standard deviation there would imply more evidence than the models provide.

The [regional comparison](oxygen_regional_validation.md#optional-comparison-of-model-coverage) used the same 12 inputs as the control. It covers Ecuador and Peru from 94°W to 74°W and 19°S to 3°N, with 50 levels, SSP5-8.5 for 2090–2100 and a 2006–2014 reference. It retains the limited fractional decline correction and existing fills that found a change. Support here means a usable change after interpolation and filling. A filled value is not an independent observation at that location or depth.

## Impact on the ensemble

Counts exclude the buffer and land. One wet cell here means one location at one depth. One model value is one member at such a cell. These counts do not measure area or volume.

| Result | 0.05° | 0.25° |
|---|---:|---:|
| Original model values | 30,466,890 | 1,243,290 |
| Excluded model values | 7,773 | 320 |
| Wet cells losing at least one member | 4,008 | 166 |
| No model left, mean and sample SD missing | 92 | 4 |
| One model left, sample SD missing | 830 | 34 |
| Two to four models left | 3,086 | 128 |
| Largest absolute mean shift, mmol/m³ | 8.60 | 8.00 |
| Largest absolute sample SD shift, mmol/m³ | 3.47 | 2.21 |

The shifts compare cells that lost members and still have the corresponding statistic. At 5,275 m, the deepest wet level, only MPI-ESM1-2-HR contributed. The fine grid had 795 single-model and 36 unsupported cells. The coarse grid had 32 and 2 respectively. Even at 4,833 m, 2,084 of 3,612 wet fine-grid cells lost members. On the raw count grid, zero also occurs outside the ocean. Use the wet mask to distinguish these cases.

The pilot applies the same rule at every depth. Of the fine-grid exclusions, 7,771 occurred at 2,533 m or deeper. The remaining two were IPSL at 25.21 m at 3.20°S, 80.30°W and 80.25°W. Both retained four members. Their mean increased by about 1.51 mmol/m³ on average. No coarse-grid cell lost a member in the upper 541 m. The two fine-grid cases were the only exclusions among 21,959,005 model values in that depth range.

## What the first layers represent

The same 139,146 fine-grid ocean cells occur at the top of each model. All lack a directly interpolated change for the target depth of 0.494025 m. The regional worker uses the first available deeper change and its corresponding model historical oxygen together. The table distinguishes native model layers from the depths used by the worker on the target grid.

| Model | First native centre | First native bounds | Source of the change at 0.494 m |
|---|---:|---:|---|
| CNRM-ESM2-1 | 0.506 m | 0–1.024 m | 1.541 m in all cells |
| IPSL-CM6A-LR | 0.506 m | 0–1.024 m | 1.541 m in 139,042 cells, nearby filled values in 104 |
| MPI-ESM1-2-HR | 6 m | 0–12 m | 6.441 m in all cells |
| MPI-ESM1-2-LR | 6 m | 0–12 m | 6.441 m in all cells |
| UKESM1-0-LL | 0.506 m | 0–1.024 m | 1.541 m in all cells |

I checked the original 1° monthly oxygen file headers for both periods. The target is inside the shallowest layer for every model. It is about 1.2 cm above the first centre for three models and about 5.5 m above it for both MPI models. The [vertical interpolation step](../scripts/core/vertical_interpolate_to_reference.slurm.sh#L258) uses CDO `intlevel` on centres. The target is outside that range. Both MPI models reuse the same change through the first five target levels, from 0.494 to 5.078 m. No explicit vertical fill borrowed from deeper than 6.441 m. A propagated fill does not identify a unique donor depth.

The annual hindcast on the fine grid already had identical concentrations at 0.494 and 1.541 m across the 139,146 wet cells before the projection step. In a separate spot check at 10°S, 91°W for January 2006, October 2010 and December 2014, the monthly hindcast remapped to GLORYS lacked the first target value and contained the second. This spot check does not establish exactly which upstream step filled the annual field.

The saved projected mean, sample SD and count also matched between 0.494 and 1.541 m on both grids. Treat these two levels as the same near-surface information for this comparison.

## Branch decision and checks before a wider rebuild

Keep the existing shallow method. The [hindcast runner](../scripts/runners/ipcc_esgf_to_hindcast/run_add_anomaly_to_baseline_with_coastal_fill.sh#L54) enables upward copying of the first finite model change. The oxygen worker copies its paired historical reference too. The final fill handles leading baseline gaps. It cannot skip over a wet layer with no usable change to find a deeper donor. Label the top field **near-surface oxygen**.

The branch now excludes unsupported changes in the ordinary oxygen worker, independent of the diagnostic option. Unsupported oxygen and its fractional flag remain missing before remapping. Coarse cells also need a supported native centre. The ensemble builder checks the `oxygen_ensemble_support=exclude_missing_change` attribute on each member and on any cached output it would reuse. Display a single contributing model as a single projection. Use the wet mask alongside the count.

1. After seasonal work clears, repeat the [regional comparison](oxygen_regional_validation.md#optional-comparison-of-model-coverage) with the integrated worker and the same inputs. Verify the table above, donor depths, unchanged retained fine-grid values, zero fallback count, and independent mean, sample SD and count at both resolutions. Check the IPSL mask differences and any effect of the regional boundary. These counts apply only to this tile.
2. Before scaling up, stage one scenario and window in a separate output tree. Check model membership, memory, storage and elapsed time at full size. Repeat the period checks below on the staged monthly and seasonal ensembles. The regional comparison covers whole-window products only.
3. Regenerate oxygen deltas with paired historical fields from the source climatologies. Rebuild all five oxygen members, mean, sample SD, count and dependent exports at both resolutions. Keep the hindcast and unrelated variables unchanged. Never mix older oxygen products with corrected members.

## Local checks of the integrated worker

The offline regional tests cover zero, one, two and five contributing models on both grids. The one-model case uses a historical concentration and a change that are both zero. The result must still count. The two-model case checks the mean and sample SD against known values. Tests also check rejection of unmarked members and cached ensembles.

Across the cached Peru and Ecuador checks, 16 projection and ensemble files and 10 historical test files matched the earlier supported values, fractional flags and masks exactly. The export checks decoded 64 rasters from the model sample and another 64 from a synthetic case with missing projections. These tests cover the integrated worker locally. The GRIT run below tested the earlier separate filtering step.

## Local changes after the global trial

The shared delta and downscaling batch worker reads the original NetCDF inputs in place. It checks device, inode, size and modification time before calculation, after calculation and before publication. Keep the inputs stable until the batch finishes. Intermediate files stay in private scratch. The worker stages each output beside its destination using a rename where possible and a checked copy across filesystems. When producing both grids, it finishes staging and checking both before replacing either file. Each final rename is atomic. An interruption between the two renames can leave mixed versions, so rerun that pair before building an ensemble.

The final upward fill now scans one depth at a time across columns. The first finite baseline still defines the boundary for oxygen columns with an unsupported change. A missing projection at that boundary stops the search. A supported donor supplies both oxygen and its fractional flag. The upstream paired change and history fill is unchanged.

New dated projections use a single time origin and calendar for `time` and `time_bnds` on both grids. The worker removes detached historical bounds and labels, takes period metadata from the future anomaly and preserves the original definition of DJF. For whole windows, a historical timestep count is discarded and the future count is carried over only when the dates match. Old files on GRIT require a separate rebuild or metadata repair.

The local regression fixtures in [test_pipeline_safeguards.py](../scripts/tools/test_pipeline_safeguards.py) exercise whole windows, monthly and seasonal products, direct input reads, changes to source files, staging failures and the cross-filesystem fallback. The top-fill test compares the values, flags and diagnostics with a scalar reference. The [ensemble tests](../scripts/tools/test_ensemble_climatology.py) check the two resolutions independently. These are offline tests. The SSP2-4.5 efficiency pilot used the earlier oxygen calculation, so its timing does not establish the speedup of the corrected worker.

## Monthly and seasonal ensembles

Set `CLIMATOLOGY_MODE=monthly` or `CLIMATOLOGY_MODE=seasonal` consistently for future organization and ensemble building. For an oxygen-only run, restrict the runners to `ORGANIZE_SCOPES=future` and `VARS=o2`. The organizer preserves the mode directory under each curated resolution. The builder processes the 12 months or four seasons sequentially per resolution. Each mean, sample SD and count file includes a tag such as `_month_02_` or `_season_DJF_`. The default `whole` mode keeps the original paths and filenames.

The builder verifies the period, contributing timestep count, midpoint and bounds on each member and cached statistic, even when the optional whole-window year check is disabled. For 2090–2100, DJF spans 2089-12-01 through 2100-02-28. Seasonal members must also agree on weighting and season count. The builder takes the time coordinate and bounds from the validated first member. Use a fresh output tree for validation. A cache skip checks metadata and does not detect changed scientific values.

Run `python3 -B scripts/tools/test_ensemble_climatology.py` locally with Bash 5, CDO, NumPy, xarray and netCDF4. The synthetic checks cover both resolutions, all 16 periods and whole-window output, including missing values, invalid period combinations and cache reuse.

## Original regional pilot run

GRIT job 1365521 ran on hpc-13 for 9 minutes 22 seconds at commit `a14df8f` and exited 0. It used two CPUs, sequential members and local scratch, which was released. Peak sampled memory was 2,072,908 KiB. The seasonal array excluded hpc-13 and remained separate. Input metadata matched before and after. Shared storage served the input reads.

The private output directory is `/home/ibrito/oxygen-a14df8f.bglHSmb9/validation-1365521`. All 16 regional member and ensemble files and five source maps reopened. Both grids passed independent NumPy checks of the mean, sample SD and count. Every retained fine-grid value matched its control. Counts of missing changes matched the earlier diagnostic for every model and depth. The optional metadata utility `ncatted` was unavailable, so the worker skipped extra ensemble annotations. The pilot did not change production files, run a rebuild or update the viewer.
