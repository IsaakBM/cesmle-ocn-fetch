# Three ways to correct oxygen projections

[Open the local comparison](../cache/oxygen_three_way/compare.html) to switch between observations, historical hindcast checks and the future scenario, and inspect adjacent sites where the raw sum crosses zero.

**Recommendation** · Keep the negative-only rule experimental. It preserves every nonnegative sum, but it introduces a jump at zero and gives no clear improvement in ensemble accuracy. The unit conversion remains necessary under all three approaches. The [branch pilot](oxygen_pipeline_subset.md) now tests limited decline through both output grids. Production remains unchanged.

## What changed

Apply the rule separately to each model before calculating the ensemble mean, sample SD and valid count. Work in mmol/m³ using unrounded values. B is the earlier hindcast, H the historical model, F the later model and D the converted change. The raw sum is B + D.

| Method | Result |
|---|---|
| Floor at zero | Use the larger of zero and the raw sum. Flag imposed zeroes. |
| Limited decline | Use B × F / H if D < 0 and B < H. Otherwise keep the raw sum. |
| Negative only | Use B × F / H if the raw sum is strictly negative. Preserve zero and every positive sum. |

With nonnegative inputs and D = F − H, a negative sum implies H > B and H > 0. Thus both fractional rules agree on every negative case. The difference comes from other model results. Preserve missing data and exclude invalid inputs from the paired tests.

## Validation

These are mean absolute errors in mmol/m³. Lower is better. The comparison reuses the original samples. The Argo measurements are external observations, but we had already examined them before proposing the third method.

| Sample | Count | Floor | Limited | Negative only |
|---|---:|---:|---:|---:|
| Argo monthly, individual negative sums | 14 | 4.671 | 2.866 | 2.866 |
| Argo monthly, affected five-model means | 12 | 2.855 | 2.952 | 2.977 |
| Argo monthly, all means | 529 | 23.969 | 24.009 | 23.972 |
| Argo monthly, measured below 1 | 28 | 29.455 | 29.628 | 29.474 |
| Hindcast annual, affected means | 22 | 1.199 | 1.261 | 1.262 |
| Hindcast annual, all means | 1,937 | 7.092 | 7.054 | 7.093 |

The 2011–2014 good-quality Argo subset with negative sums comes from just two floats. Both fractional methods beat flooring for 13 of 14 individual negative results. Negative only and flooring each had six closer ensemble means. The earlier unchanged baseline had an affected mean error of 2.718. The large errors below 1 persist under all three rules. Only three affected monthly ship comparisons were available from the direct METEOR matches. Flooring gave the smallest affected ensemble error on both cruises. The GP16 interpolation check contained no negative sums.

The annual hindcast validation used 2006–2009 as the baseline and 2011–2014 as the target. On all matched means, the two shorter time splits changed the ranking between the original two methods. These small differences do not establish a universal winner.

## Future projections and the cutoff

SSP5-8.5, 2090–2100, four levels from 318 to 541 m. Of 2,378 valid annual model results, 288 were negative. Negative only preserved all 2,090 nonnegative values, including 233 changed by limited decline. Across the 143 affected locations and depths with all five models, the averages of the cell means and cell sample SDs were as follows.

| Method | Mean | SD | Reversed east–west order at zero crossings |
|---|---:|---:|---:|
| Floor | 1.398 | 1.335 | 0 of 8 |
| Limited | 2.026 | 0.664 | 0 of 8 |
| Negative only | 1.987 | 0.696 | 7 of 8 |

The boundary check uses adjacent 1° longitude samples from the same model, latitude, depth and period, with one negative and one nonnegative raw sum. It compares the sign of the eastward difference before and after correction. A reversal is a warning about spatial behavior. It cannot establish the true ocean gradient. At 10°S and 541 m, for example, CNRM declined from 0.827 at 92°W to −0.913 at 91°W. Negative only returned 0.827 and 4.353. Limited decline returned 5.924 and 4.353.

The discontinuity exists even with the same baseline and historical model. Take B = 2 and H = 10. For a loss of 2.00 the negative-only estimate is zero. Increasing the loss to 2.01 raises the estimate to 1.598. This can create apparent features in a depth section or time series. Flooring remains continuous and creates imposed zeroes. Limited decline remains continuous for positive H and can alter valid positive estimates.

## Local reproduction

Use the existing [projection samples](oxygen_correction_pilot.md), [historical months](oxygen_historical_validation.md) and [independent profiles](oxygen_independent_observations.md). Those reports describe coverage, sources, quality control and matching. This run needs only the local inputs and earlier result CSVs. The replay verifies the previous data columns and sample counts. It writes to a separate ignored directory and does not invoke remote commands.

```sh
p=scripts/tools/oxygen_pilot
out=cache/oxygen_three_way
python3 -B "$p/three_way.py" cache
python3 -B "$p/three_way_report.py" "$out"
O2_OBS="$out/oxygen_observations" O2_HISTORY="$out/oxygen_history" O2_SAMPLES="$out/oxygen_pilot/samples.csv" python3 -B -m unittest discover -s "$p" -v
```

Inspect `boundaries.csv` for all 63 crossing pairs, including seasonal and January samples. These repeat locations. The three output directories contain the per-model, ensemble and validation tables. The new historical arrays have the suffix `_negative_only` and share the original `_valid` masks.
