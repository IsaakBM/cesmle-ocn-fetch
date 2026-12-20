# Historical oxygen validation

[Follow-up validation against independent observations](oxygen_independent_observations.md)

[Open the interactive scorecard](../cache/oxygen_history/validation.html) · [Original projection pilot](oxygen_correction_pilot.md)

**Recommendation** · Advance limited declines to a small, independent profile test. Keep flagged flooring as the comparison. The unit correction is justified. The historical test gives mixed evidence about the rule for negative values, so keep both methods experimental. No production change or rebuild was made.

## Main result

The baseline was 2006–2009. Each of five models supplied its own historical change to 2011–2014. We held out the later biogeochemical hindcast for scoring. The table gives mean absolute errors in mmol/m³. Smaller is better.

| Annual comparison | Count | Baseline unchanged | Floor | Limited |
|---|---:|---:|---:|---:|
| Individual model sums below zero | 26 | **1.791** | 3.877 | 2.065 |
| Five-model means where any sum was negative | 22 | 1.620 | **1.199** | 1.261 |
| Five-model means where the baseline was below 20 | 435 | **1.928** | 2.077 | 2.073 |
| All five-model means | 1,937 | **6.000** | 7.092 | 7.054 |

The limited rule was closer than flooring for all 26 negative annual member results. These were four CNRM, four IPSL and 18 MPI-HR results. MPI-LR and UKESM had no negative annual sums in the matched sample. The limited rule also changed 1,576 nonnegative member results, so the overall comparison measures more than repair of negatives.

Averaging changes the answer. At all 22 affected locations and depths, the floored members fell on both sides of the target. Their errors could cancel. Thirteen floored means were already above the target, so raising them further increased error. Flooring yielded the closer mean at 14 of 22 pairs. The limited rule had smaller absolute average bias (+0.120 versus −0.359), and reduced average sample SD from 3.446 to 2.939. The SD change alone says nothing about accuracy.

## Seasonal checks

| Time of year | Negative member results | Floor error, individual | Limited error, individual | Affected five-model pairs | Floor error, mean | Limited error, mean |
|---|---:|---:|---:|---:|---:|---:|
| Dec–Feb | 41 | 2.389 | 1.007 | 36 | 1.084 | 1.242 |
| Mar–May | 26 | 4.106 | 2.627 | 24 | 1.333 | 1.457 |
| Jun–Aug | 34 | 3.517 | 2.127 | 33 | 1.452 | 1.511 |
| Sep–Nov | 31 | 2.966 | 1.706 | 28 | 1.646 | 1.736 |

Limited declines were closer on every one of the 132 negative seasonal member records. Flooring had lower average absolute error for the affected five-model means in all four seasons. Seasonal records repeat locations. Annual, seasonal and monthly summaries overlap and should never be pooled as independent observations.

On the full sample the unchanged baseline had the smallest error for the annual average, all seasons and all calendar months. This is a short historical comparison. It cannot justify assuming no future change. When testing 2006–08 against 2009–11, the floor had a slight overall annual advantage (5.215 versus 5.223). For 2009–11 against 2012–14 the limited rule was slightly better (6.467 versus 6.508). Both shorter comparisons reuse years from the main test.

## Low oxygen and gradients

- Of 1,937 annual target pairs, 430 fell below 20 mmol/m³. Flooring estimated 434 and limited declines 432. Both missed 13 such pairs. They added 17 and 15 false positives respectively. The sampled counts are proxies for spatial extent. They do not measure ocean area or volume.
- At those same 430 target pairs, average target oxygen was 5.03. Both estimates were too high on average, at 5.75 for the floor and 5.83 for the limited rule. Cutoffs of 5, 20 and 50 are diagnostics only.
- Mean absolute error in adjacent vertical gradients was 5.76 for flooring and 5.72 for limited declines per 100 m. Adjacent east–west differences had errors of 2.54 and 2.53 per degree. Carrying the baseline forward gave 5.34 and 2.43 respectively. Gradients use valid samples at both ends.

## Scope and limitations

We sampled the completed GRIT monthly 0.25° hindcast and the five historical 1° series on common vertical levels and coincident grid centres. The sample covers 15 latitudes from 10°N to 55°S, 25 longitudes from 94°W to 70°W and eight depths near 0.5, 56, 110, 222, 318, 380, 454 and 541 m. Of 3,000 possible pairs, the main annual analysis retained 1,937 with complete hindcast and all five models in both periods. Each retained location and depth has equal weight. No coastal filling was used. This test does not exercise the final 0.05° production grid.

- Convert model oxygen from mol/m³ to mmol/m³ once. Given early hindcast B, early model H and late model F, flooring uses max(0, B + F − H). Limited decline uses B × F / H when F < H and 0 ≤ B < H, and the raw sum otherwise. Apply the rule before averaging members. The unchanged benchmark is B.
- Require complete months. Weight months equally for annual averages. For seasons, weight months by source calendar days within each season-year and average years equally. December belongs to the following January’s year. DJF 2006 starts December 2005. DJF 2011 starts December 2010. No source month appears on both sides of the same comparison.
- Over the original deep pilot sample, reconstructed 2006–2014 annual, January and seasonal climatologies agreed with the archived finite values within 0.000022 mmol/m³. The calculations are reproducible, but the hindcast is a model product. Its sampled monthly minimum was about 1 mmol/m³. This test cannot establish whether a predicted zero represents real anoxia. Four-year averages also include variability that may differ in timing between model simulations and the hindcast.
- Before choosing a rule, compare repeated independent oxygen profiles at 10–15°S from roughly 110 to 454 m, including very low concentrations and nearby controls. Check member and ensemble errors separately. Resolve IPSL remapping and coastal masks in isolated end-to-end tests. Do not use the accuracy of a mean to justify interpreting imposed zeroes as observations.

## Reproduction

The cached run requires local Python 3 and NumPy. Only the optional initial read requires GRIT with netCDF4. It uses a single low-priority serial reader and streams selected data to the local worktree. Production scripts and seasonal jobs are separate.

```sh
pilot=scripts/tools/oxygen_pilot
out=cache/oxygen_history
mkdir -p "$out"
if [ ! -s "$out/months.npz" ]; then
  ssh -T grit 'env OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 nice -n 15 python3 -B -' \
    < "$pilot/sample_history.py" > "$out/months.npz" || exit 1
fi
python3 "$pilot/validate_history.py" "$out"
O2_HISTORY="$out" python3 "$pilot/test_history.py" -v
python3 "$pilot/history_report.py" "$out"
```

The input archive includes source paths, units, dates and calendar weights. Its SHA-256 was `78e68434fbe35dc923bf65bd7bf2a01d73039ae304fc6d007201c6a49143f976`. Local outputs include `ensemble.csv`, `members.csv` (divide absolute error sums by n), `diagnostics.csv`, `validation.html` and `validation.npz`. Each split and time slice in the latter stores early hindcast and models (0–5), later hindcast and models (6–11), raw sums (12–16), floored values (17–21) and limited values (22–26). Apply its matching `_valid` mask before analysis.
