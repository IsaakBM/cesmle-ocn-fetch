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

Inspect IPSL mask differences, unexpected zeros, unfilled cells and the depth of shallow donors. A no-change fallback means the worker lacked a donor. Investigate any such occurrence before considering a wider run. The test verifies the native model change and shared mask, fractional transfer, flag coverage, dates, coarse-grid coverage, and ensemble statistics against independent calculations. It does not measure agreement with observations or establish global memory requirements.
