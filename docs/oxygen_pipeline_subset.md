# Oxygen correction through both output grids

The local pilot passed for CNRM-ESM2-1, IPSL-CM6A-LR, MPI-ESM1-2-HR, MPI-ESM1-2-LR and UKESM1-0-LL. The branch changes only the oxygen calculation. No production rebuild or GRIT job was started.

## What changed

For each model, let B be hindcast oxygen, H historical model oxygen and D the model change, future minus historical. Convert H and D once to mmol/m³. When D is negative and B is smaller than H, transfer the percentage loss with B × (H + D) / H. Otherwise use B + D. The fractional rule applies even when the additive result would still be positive. It never divides by zero for nonnegative inputs.

The delta worker stores H as `o2_model_historical` beside `o2` (D) in the original model units, sharing the paired model mask. The two fields follow the same remapping, shallow donor and deterministic coastal filling steps. The add worker requires a hindcast in mmol/m³ and uses a factor of 1,000 for mol/m³ or 1 for mmol/m³. It rejects unknown units, mismatched masks, manual rescaling, manual bounds and negative source concentrations. A donorless layer with complete filling enabled uses the existing zero-change fallback. The log records the count separately.

The 0.05° NetCDF carries `o2_fractional_applied` (1 fractional, 0 additive, missing outside coverage). After distance-weighted remapping to 0.25°, 1 means at least one positively weighted source used fractional decline. The final grid must have centres nested in the native grid. The remap initially created five extra values per model at missing centres. Reapplying the native coverage mask removed them. The ensemble worker requires corrected members and excludes flags from mean, sample SD and valid count. The raster exporter ignores flags and uses portable temporary names for concurrent writers.

## Projection check off Peru

The model climatologies are cached annual samples for 2006–2014 and SSP5-8.5 in 2090–2100, from 94°W to 79°W at 5°, 10° and 15°S. The four depths are 318.127, 380.213, 453.938 and 541.089 m. The 0.05° oxygen hindcast and temperature mask come from decoded baseline tiles. The model samples are spaced 1° in longitude and 5° in latitude. Interpolated counts test pipeline behaviour and cannot estimate regional prevalence or local coastal accuracy.

| Model | Fine-grid coastal fills | Negative additive sums | Fractional transfers |
|---|---:|---:|---:|
| CNRM | 6,875 | 163,552 | 200,605 |
| IPSL | 21,999 | 117,883 | 165,124 |
| MPI-HR | 6,875 | 28,964 | 49,220 |
| MPI-LR | 3,478 | 34,760 | 62,443 |
| UKESM | 6,875 | 0 | 51,900 |
| Total | 46,102 | 345,159 | 529,292 |

Each model had 228,979 valid cell-depth values on the fine grid and 9,451 on the coarse grid. No negative concentrations, imposed zeros or donorless fallbacks remained. The fine grid matched a separate proportional-loss calculation. Coarse values matched CDO remapping of oxygen alone with the same centre mask. The model mean, sample SD and count matched independent NumPy calculations on both grids. All 64 depth rasters matched NetCDF when decoded within half a storage increment. This includes five models and three statistics at four depths and two resolutions. The full catalogue manifest test requires unrelated products and was excluded.

At 10°S, 91°W and 318.127 m, the five corrected members give a mean of 1.304 and sample SD of 0.613 mmol/m³. This reproduces the [earlier point result](oxygen_correction_pilot.md) to three decimals.

## Time-series and seasonal checks

The Ecuador check starts from monthly historical samples at adjacent 1° rows (1°S and the equator) across eight levels and the same longitudes. It builds annual climatologies for 2006–2009 and 2011–2014. The sampled early hindcast was expanded by nearest neighbour to exercise both resolutions. Its shallowest sampled level was missing everywhere. The existing top fill copied the next available level (55.76 m in this sparse fixture) and its correction flag. Neither the interpolated grid nor the filled surface should be treated as an independent observation.

Synthetic tests exercised all four seasons, their time bounds, no-change fallback, conversion guards and the additive and fractional cases. See the [observation comparison](oxygen_independent_observations.md) for the limits of the evidence on predictive accuracy.

## Reproduce offline

Use the correction worktree with Bash 5, CDO, NCO, GDAL and Python with NumPy, netCDF4, xarray, pandas and GDAL bindings. The projection run reads `cache/oxygen_pilot/samples.csv` and the adjacent viewer checkout’s baseline tiles. The time-series run reads `cache/oxygen_history/months.npz`. Each uses a new directory under `cache/` and runs workers locally.

```sh
python3 scripts/tools/oxygen_pilot/run_subset.py --export
python3 scripts/tools/oxygen_pilot/run_subset.py --history-only
python3 scripts/tools/test_pipeline_safeguards.py \
  SafeguardTests.test_oxygen_transfer_edges \
  SafeguardTests.test_oxygen_guards_and_top_fill \
  SafeguardTests.test_seasonal_oxygen_limited_decline
```

## Before any rebuild

After seasonal work finishes, check a contiguous full-resolution coastal tile with the original model and hindcast NetCDFs, including IPSL mask coverage, shallow donor depths, memory and runtime. Existing single-field oxygen deltas cannot support this method. Regenerate oxygen deltas from existing climatologies into a separate output tree, then regenerate all five corrected members, mean, sample SD, count and downstream exports for each affected period. Keep the UKESM chlorophyll investigation separate.
