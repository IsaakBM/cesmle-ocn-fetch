# Ecuador–Peru oxygen validation on GRIT

This branch prepares one isolated annual test using the existing delta, coastal fill, downscaling and ensemble workers. It does not submit jobs. No production data, app products or seasonal checkout files are replaced.

## Scope

- Use the 2006–2014 biogeochemical hindcast for oxygen and GLORYS temperature for the wet mask. Compare each model’s 2006–2014 climatology with its SSP5-8.5 projection for 2090–2100.
- Include CNRM-ESM2-1, IPSL-CM6A-LR, MPI-ESM1-2-HR, MPI-ESM1-2-LR and UKESM1-0-LL with the original members in [sample.py](../scripts/tools/oxygen_pilot/sample.py).
- Evaluate 94°W–74°W and 19°S–3°N including the Galápagos at all 50 depths, approximately 0.49–5,728 m. The unpadded grids have 401 × 441 and 81 × 89 centres at 0.05° and 0.25°.
- Stage contiguous slices from the original NetCDFs. Include 1° around the evaluation area at both output resolutions and 2° around it on the 1° model grid. The first margin covers the ordinary 12-step fill. Forced filling can extend farther, so review its counts before extrapolating to a global rebuild.
- Follow the hindcast runner’s distance-weighted change remap to 0.25°, bilinear transfer to 0.05° and distance-weighted final remap to 0.25°. The earlier sparse [offline pilot](oxygen_pipeline_subset.md) used bilinear interpolation in the first step.

## Checks before execution

The working branch is `codex/oxygen-correction-pilot`. Use a separate clean checkout outside the shared production tree. Run the following from the repository root. The first command tests a synthetic four-depth region locally. The second reads headers, coordinates and file metadata only and requires the GRIT source paths.

```sh
python3 -B scripts/tools/oxygen_pilot/test_regional.py
python3 -B scripts/tools/oxygen_pilot/regional.py
```

The [Slurm script](../scripts/tools/oxygen_pilot/regional.slurm.sh) requests only hpc-13. Launch it from a private, clean branch checkout under the GRIT home directory. The worker checks the actual hostname and allocation, then compares accounting with the live queue. All 12 SSP245 comparison tasks in array 1365180 must have succeeded or still be running or pending with hpc-13 explicitly excluded. A missing task, a failed task, a conflicting downscaling job or inconsistent state stops execution before staging. Staging reads the shared files once per subset, so shared storage traffic can still overlap seasonal work.

The initial resource request is two CPUs, 16 GiB RAM and eight hours for five sequential members. These are estimates. Allow 16 GiB free on the private filesystem. Use Python 3.10+ with netCDF4, xarray, NumPy and pandas, Bash, Git and CDO. NCO adds optional ensemble annotations. The regional test stops at NetCDF ensemble products.

## Reviewing a completed run

Each run uses a private temporary directory on the local disk under `/tmp`. The worker saves diagnostics and successful NetCDF products under `validation-<job-id>` in the private checkout, then releases the temporary directory. The `COMPLETE` file confirms that all products were copied. The Slurm log records both locations. A successful run produces the following files.

| File | Review |
|---|---|
| `inputs.json` | Twelve paths, file sizes, modification times and contiguous index ranges. Inputs are checked again after processing. |
| `by_depth.csv` | Valid coverage, oxygen range in mmol/m³, zeroes and fractional flags by member, depth and resolution. Native rows also show raw negative sums, filled changes and shallow values copied from deeper levels. |
| `summary.json` | Git revision, timing, peak resident memory of the driver and largest child, full padded fill counts, unpaired model cells and a fallback review flag. Use Slurm accounting for job-level resource measurements. |
| `<model>/delta.log` and `<model>/add.log` | Worker diagnostics including forced filling, no-change fallback, and conversion factors. |
| `products/future/` | Corrected members and ensemble mean, sample SD and valid count at both resolutions. Outputs include the buffer. |

Inspect IPSL mask differences, unexpected zeros, unfilled cells and the depth of shallow donors. The oxygen worker records missing donors separately and leaves their changes missing. A zero fallback now fails validation. The test verifies the native model change and shared mask, fractional transfer, flag coverage, dates, coarse-grid coverage, and ensemble statistics against independent calculations. It does not measure agreement with observations or establish global memory requirements.

## Optional comparison of model coverage

The oxygen worker always excludes unsupported changes, including when diagnostic files are disabled. The job script accepts `--support-pilot` to add a comparison with the former method and save source maps in `products/support/`. The model files in this private run exclude a value only when the worker could find no change to apply. The pilot retains genuine zero changes. It also retains values supplied by the existing coastal and vertical fills. It uses the same rule at every depth. This is an experiment on a regional tile. A missing donor on this tile may be available in a larger domain.

The validator checks the worker’s own outputs at both resolutions. It reconstructs the earlier baseline carry-forward in scratch controls only. In new runs, `by_depth.csv` describes the corrected members, `OXYGEN NO DONOR` counts unfilled changes including the buffer, and `review_fallback` signals their presence. `ANOMALY FALLBACK ZERO` must be zero. For the original comparison job 1365521, `by_depth.csv` described the control before exclusion. Both versions exclude the buffer in the comparison tables.

| Diagnostic | Meaning |
|---|---|
| `donors.csv` | Counts by model and target depth on the fine grid. Native paired counts refer to the 1° inputs already interpolated to target depths. Vertical donor depths refer to the target grid. |
| `products/support/*.nc` | On the padded fine grid, −1 marks an unsupported change, −2 a propagated fill, −3 a change present before the fill stage and −4 an ordinary coastal fill. Nonnegative values are zero-based indices of the donor depth. Land is masked. |
| `comparison-0p05.csv`, `comparison-0p25.csv` | Per-depth wet cells, excluded member values, cells losing one or more members, and counts by remaining coverage from zero to five. Differences in mean and sample SD use cells losing members where the corresponding statistic is defined both times. |

The pilot masks unsupported changes before the final distance-weighted remap. A coarse cell also needs a supported fine-grid centre. The ensemble worker is checked against independent NumPy calculations at both resolutions. Counts include zero over wet cells with no remaining change. The mean needs one member and the sample SD needs two.

To generate the offline review with Python and pandas, copy `COMPLETE`, `donors.csv` and both comparison files from the same successful run into a private directory. This command writes `review.html` there.

```sh
python3 scripts/tools/oxygen_pilot/support_report.py /path/to/validation-directory
```

See the [regional coverage and shallow layer review](oxygen_support_pilot.md) for the findings.
