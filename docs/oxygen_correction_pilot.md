# Five-model oxygen correction pilot

[Compare all three methods, including the negative-only rule](oxygen_three_methods.md)

[Historical validation results and scorecard](oxygen_historical_validation.md)

**Decision as of 20 December 2026** · Convert the oxygen change once before addition. Keep both negative-value treatments experimental. Validate the limited decline against independent profiles and use the flagged zero floor as the comparison. Neither the production worker nor its defaults have changed. No rebuild was launched.

[Open the local interactive comparison](../cache/oxygen_pilot/comparison.html) after generating it with the commands below. Select a site, season and depth to inspect each model, the mean and the sample standard deviation (SD).

## Why the choice matters

At 10°S, 91°W and 318 m, four of five annual changes exceed the available oxygen. The 2006–2014 hindcast is 1.927 mmol/m³. For 2090–2100 under SSP5-8.5 the treatments differ substantially.

| Annual result in mmol/m³ | Raw sum | Floor at zero | Limit the decline |
|---|---:|---:|---:|
| CNRM-ESM2-1 | −11.738 | 0 | 0.941 |
| IPSL-CM6A-LR | −7.778 | 0 | 1.678 |
| MPI-ESM1-2-HR | −2.806 | 0 | 1.431 |
| MPI-ESM1-2-LR | −10.087 | 0 | 0.459 |
| UKESM1-0-LL | 2.012 | 2.012 | 2.012 |
| **Mean** | **−6.079** | **0.402** | **1.304** |
| **Sample SD** | **5.638** | **0.900** | **0.613** |

The floor preserves every nonnegative result. A zero introduced by this rule cannot establish anoxia. Limiting the decline avoids all imposed zeroes in this sample but alters positive values too. At 35°S, 80°W and 318 m it changes the MPI-LR annual result from 82.00 to 95.94 even though no member went below zero there. At 55°S, 79°W and 318 m both methods agree, with an annual mean of 270.93. The MPI-LR control changes from the production value 301.172 to 276.884 after conversion.

## Experimental design

The pilot replays the oxygen addition step offline on completed GRIT files. It samples eight latitudes (1°, 5°, 10°, 15°, 25°, 35°, 45° and 55°S), 16 longitudes (94°W through 79°W) and four depths (318.127, 380.213, 453.938 and 541.089 m). The integer degree centres coincide on the 1° model, 0.25° anomaly and 0.05° hindcast grids. January overlaps DJF. Keep time slices separate. These targeted samples do not estimate regional area or volume.

For each model, B is the hindcast, H and F are historical and future model concentrations, and D is the stored remapped model change. The code reads actual units and converts each input to mmol/m³. For this run, B already uses mmol/m³ and H, F and D use mol/m³. Multiplying D by 1,000 recovers the intended change. Check D against F − H after conversion, with tolerance 0.000002 mmol/m³ for source precision.

- **Raw** = B + D in matched units. Preserve this value and the below-zero flag for diagnostics.
- **Floor** = max(0, B + D).
- **Limited** = B × F / H when D < 0 and 0 ≤ B < H. Otherwise use B + D. This condition guarantees H > 0.

Both methods use the same paired inputs. Each slice has 2,378 valid model samples out of 2,560. Of 182 exclusions, 175 lack the hindcast and seven IPSL cases lack a paired model input despite a finite change. Keep these missing. Resolve IPSL grid and mask consistency before applying the method between grid centres. The earlier viewer cross-check used 2,350 annual samples shared with an independent reconstruction. Those still produce 282 negative sums. The 28 additional pairs yield six more.

## Results

| Slice | Negative raw sums | Other sums changed by limiting | Affected five-model cells | Floor mean / SD | Limited mean / SD |
|---|---:|---:|---:|---:|---:|
| Annual | 288 | 233 | 143 | 1.40 / 1.34 | 2.03 / 0.66 |
| January | 286 | 235 | 142 | 1.43 / 1.34 | 2.03 / 0.67 |
| Dec–Feb | 284 | 237 | 142 | 1.45 / 1.36 | 2.07 / 0.68 |
| Mar–May | 296 | 228 | 144 | 1.44 / 1.38 | 2.12 / 0.66 |
| Jun–Aug | 291 | 226 | 146 | 1.47 / 1.39 | 2.11 / 0.69 |
| Sep–Nov | 281 | 243 | 142 | 1.41 / 1.35 | 2.04 / 0.68 |

The last two columns average the cell means and the cell sample SDs separately, in mmol/m³, over affected locations and depths. Each slice has 470 cells with all five models. Affected means at least one negative raw sum. Limited declines reduced SD in all 143 affected annual cells and all 574 affected seasonal cell records. Smaller spread alone does not demonstrate better accuracy.

| Negative sums by model | Annual | January | Dec–Feb | Mar–May | Jun–Aug | Sep–Nov |
|---|---:|---:|---:|---:|---:|---:|
| CNRM | 147 | 146 | 146 | 146 | 150 | 146 |
| IPSL | 105 | 104 | 104 | 107 | 106 | 98 |
| MPI-HR | 19 | 17 | 17 | 20 | 18 | 20 |
| MPI-LR | 17 | 19 | 17 | 17 | 17 | 17 |
| UKESM | 0 | 0 | 0 | 6 | 0 | 0 |

## Before a production decision

1. Evaluate both approaches on independent repeated or held-out historical profiles with matched periods, units, depths and seasons. Compare errors, imposed zeroes, changes in low-oxygen extent and ensemble spread. Include positive controls off Chile. Never infer observed anoxia from the floor.
2. Check consistent historical and future remapping for IPSL. For limited declines, align H and F to the same target cells and define handling for missing inputs and coastal fill. This point test bypasses the full remap, coastal fill, top fill and export workers.
3. Only after choosing a method, test it end to end on isolated small grids for both output resolutions. Require per-member flags, valid-model counts, sample SD and protection against double conversion before any production submission.

## Reproduce locally

Run from this worktree. The optional SSH step only reads completed inputs and writes the CSV locally. Skip it when the cached sample is available. Remote dependencies are NumPy and netCDF4. Local calculations and the report use Python 3, with NumPy for the independent test.

```sh
mkdir -p cache/oxygen_pilot
pilot=scripts/tools/oxygen_pilot
out=cache/oxygen_pilot
if [ ! -s "$out/samples.csv" ]; then
  ssh -T grit 'python3 -B -u -' < "$pilot/sample.py" > "$out/samples.csv" || exit 1
fi
python3 "$pilot/compare.py" "$out/samples.csv"
O2_SAMPLES="$out/samples.csv" python3 "$pilot/test_compare.py" -v
python3 "$pilot/report.py" "$out"
```

The ignored local directory contains the inputs, member results and flags in `members.csv`, ensemble means, SDs and counts in `ensembles.csv`, summaries in `by_slice.csv` and `by_model.csv`, and the offline `comparison.html`. Input SHA-256 for this run is `b64e3030d89d86bc752378f394c44f99c0117d47c61027f0cc0c8293c47a6c9b`.
