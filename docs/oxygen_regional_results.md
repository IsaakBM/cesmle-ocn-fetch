# Ecuador–Peru oxygen validation results

**The calculations passed. Review how missing projections contribute to the ensemble before a global rebuild.** At 5,275 m the ensemble count showed five members at all 831 wet fine-grid cells. Only one model supplied a change at 795 of those cells. The other 36 cells had no model change available and a sample SD of zero.

## Run record

GRIT job 1365480 completed on hpc-13 on 20 December 2026 with exit code 0 in 5 minutes 28 seconds. The [regional procedure](oxygen_regional_validation.md) ran at commit `3964150` with two CPUs and 16 GiB requested. Slurm sampled a peak of 1,304,624 KiB. The Python driver recorded a higher peak of about 2 GiB. These numbers cover only this tile.

The five members ran sequentially. All remaining seasonal tasks excluded hpc-13. The job read the existing climatologies, staged contiguous slices on local disk, saved 16 private NetCDF files and released local scratch. The shared input filesystem still carried reads. This run does not measure their effect on other jobs.

The private GRIT directory is `/home/ibrito/oxygen-3964150.Ni3VIbcv/validation-1365480`. The original inputs had unchanged sizes and modification times at the end of validation. No products were published. Optional ensemble annotations were skipped because ncatted was unavailable. HDF5 logged missing optional quantization attributes during ensemble calculations. The saved files reopened and the numerical checks passed.

## Checks and coverage

The 2006–2014 reference and SSP5-8.5 projections for 2090–2100 covered 50 levels from 0.49 to 5,728 m. All results below exclude the buffer. Each entry counts one model at one horizontal cell and one depth. Counts are not area or volume estimates.

| Model | Negative additive sums | Fractional transfers | Historical value retained without a usable change |
|---|---:|---:|---:|
| CNRM-ESM2-1 | 531,081 | 1,314,748 | 1,346 |
| IPSL-CM6A-LR | 487,844 | 2,460,432 | 3,924 |
| MPI-ESM1-2-HR | 35,787 | 410,096 | 182 |
| MPI-ESM1-2-LR | 46,411 | 488,896 | 975 |
| UKESM1-0-LL | 24,544 | 1,998,350 | 1,346 |
| **Total at 0.05°** | **1,125,667** | **6,672,522** | **7,773** |

- All 30,466,890 finite model values on the 0.05° grid and 1,243,290 on the 0.25° grid were positive. The transfer also limits declines where the additive result stays positive.
- Both grids passed the independent ensemble mean, sample SD and finite-member count checks. At 10°S, 91°W and 318.127 m, the fine-grid mean was 1.3043 mmol/m³ and the sample SD was 0.6131 mmol/m³.
- IPSL had 1,610 historical-only model cell-depths inside the evaluation region, or 1,990 with the buffer. These are 1° input cells. The worker required paired inputs before interpolation. The other four models had no mask mismatches.
- All five models needed gap filling for the 0.49 m change field across the entire evaluation area. The worker can copy a change from the first available deeper level. The surface projection should disclose this treatment.

## Interpreting unchanged values

Where the fill process could find no donor, the worker used a change of zero. That preserves the hindcast oxygen concentration. The resulting value is finite, so the current count includes it. The fallback is different from a modeled prediction of unchanged conditions.

During execution, the diagnostic check identified originally missing changes with both filled model history and change set to zero. Counts including the buffer matched the logged fallback count for each member. Of 7,773 such values inside the study area, 7,771 were at 2,533 m or deeper. In the upper 541 m there were two, both in IPSL at 25.21 m, among 21,959,005 finite model values.

At 5,275 m four models lacked paired inputs across the entire buffered model tile. MPI-ESM1-2-HR had 12 paired source cells. Global donor availability may differ. Treat this as a limitation of the regional calculation.

**Recommendation** · Carry a separate fallback flag through both grids. Compare the current statistics with statistics that exclude unsupported changes, report the number of contributing projections, and leave sample SD missing below two contributors. Check shallow donor depths and the IPSL source mask before any global run. These follow-up changes were not applied in this validation.
