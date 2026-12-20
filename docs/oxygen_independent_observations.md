# Independent oxygen observations

[Open the offline comparison](../cache/oxygen_observations/observations.html) · [Historical hindcast test](oxygen_historical_validation.md) · [Projection pilot](oxygen_correction_pilot.md)

**Decision** · Limited declines performed better for individual negative results. The five-model means give no clear reason to prefer that rule. Two floats supplied all the affected high-quality Argo matches. Keep the conversion fix separate from the choice of a production rule. No method was enabled.

## Primary comparison

We scored the frozen monthly estimates for 2011–2014 against delayed-mode Argo measurements flagged good. The earlier 2006–2009 hindcast is the unchanged benchmark. Errors are mean absolute differences in mmol/m³. Lower is better.

| What was scored | Count | Unchanged | Floor at zero | Limited decline |
|---|---:|---:|---:|---:|
| Individual model results below zero before correction | 14 | 2.59 | 4.67 | 2.87 |
| Five-model mean at those locations, depths and times | 12 | 2.72 | 2.86 | 2.95 |
| Other individual results changed by limiting a decline | 382 | 18.01 | 16.82 | 17.03 |
| All matched five-model means | 529 | 24.17 | 23.97 | 24.01 |

Of 989 profile-depth matches from 152 profiles on 14 floats, 529 comparisons remained after grouping repeats. For the 14 negative sums, limited decline was closer to the observations 13 times. None of those negative sums came from MPI-LR or UKESM. The five-model means split six wins each. Both corrections had larger absolute errors than the unchanged benchmark in both affected subsets. Short historical comparisons cannot determine whether future oxygen will change.

- Float 3900532 contributed six affected comparisons near 10°S, 94°W. The floor yielded the lower average ensemble error (0.86 versus 1.06). On float 6901459 near 5°S, 82–83°W, the average errors were 4.86 and 4.84. The result depends on the locations sampled.
- Tightening the spatial tolerance to 0.25° and 5 m left six affected matches on one float. Restricting the reported adjusted oxygen error to at most 1 mmol/m³ retained all 12 affected comparisons. Counting each profile separately also favored limited declines for individual negative estimates and flooring for the affected ensemble means.
- At the 28 grouped measurements below 1 mmol/m³, average ensemble errors were 29.45 (floor) and 29.63 (limited). Even under the reported-error filter they were 16.70 and 16.90 across 24 comparisons. Neither rule repairs large differences between a measurement and the local climatology. Check baseline profiles, measurement uncertainty and spatial and temporal mismatch before interpreting oxygen near zero. A floored zero cannot establish anoxia.

## Independent checks by source

| Monthly source | Negative member cases | Floor / limited error | Affected mean cases | Floor / limited error |
|---|---:|---:|---:|---:|
| Argo oxygen flagged probably good, sensitivity only | 17 | 6.55 / 5.41 | 15 | 5.22 / 5.24 |
| METEOR M90 CTD | 2 | 3.47 / 0.44 | 1 | 0.73 / 2.00 |
| METEOR M91 Winkler bottles | 4 | 4.25 / 1.48 | 2 | 4.90 / 7.08 |

The GP16 ship section near 12°S was outside the direct latitude tolerance. A separate bilinear check produced 21 cast-depth matches with no negative monthly results. It contributes no evidence on repairing negatives. The GP16 cruise also appears in GLODAP and was counted only once.

Seasonal and annual comparisons reuse the same observations. Among good Argo measurements there were 11 negative member cases for the seasonal estimates (floor 7.35, limited 5.35) and six for annual estimates (4.13 and 1.76). The affected mean errors were 3.48 and 3.56 for seasonal estimates and 0.85 and 1.04 for annual estimates. These are sensitivity tests against individual profiles, with no claim of representative sampling across a whole season or year.

## Method and provenance

The [Copernicus hindcast description](https://data.marine.copernicus.eu/viewer/expert?dataset=GLOBAL_MULTIYEAR_BGC_001_029&view=dataset) reports no data assimilation. The measurements provide external targets. No oxygen observations were fitted to either rule. We reused the complete five-model sample mask from the historical test. We did not use the later hindcast concentration as the target or recalibrate the models. All five members use the same earlier hindcast B. Model historical means H and later means F are converted to mmol/m³. The floor gives max(0, B + F − H). When B < H and F < H, the limited method gives B × F / H. Otherwise it retains B + F − H.

For direct matches, use the nearest sampled grid centre within 0.5° on each horizontal axis and the nearest eligible measurement within 10 m of each of eight levels (3 m at the surface). The grid is sparse, especially in latitude. GP16 alone uses bilinear interpolation of the inputs with four valid corners and no extrapolation. For each source, average repeat observations in the same grid location, depth, calendar year and month before scoring. GP16 is grouped by cast and level instead. Match by calendar month for the main comparison. Seasonal checks omit December 2014 because that belongs to DJF 2015. No area weighting or pooling across archives. Repeated floats and multiple levels from a cast are correlated.

Convert µmol/kg to mmol/m³ by multiplying by in-situ density in kg/m³ and dividing by 1,000. Compute density with [TEOS-10 GSW](https://www.teos-10.org/pubs/gsw/v3_06/html/gsw_rho_t_exact.html) from practical salinity converted to absolute salinity, in-situ temperature and pressure. Compute Argo depths from pressure and latitude. Exclude missing or unphysical data. No negative observation is converted to zero.

- [Argo GDAC, SEANOE, DOI 10.17882/42182](https://doi.org/10.17882/42182). These data were collected and made freely available by the International Argo Program and the national programs that contribute to it ([Argo](https://argo.ucsd.edu), [OceanOPS](https://www.ocean-ops.org)). The Argo Program is part of the Global Ocean Observing System. We selected 37 synthetic profile files from the 20 December 2026 index. Require good position, time, adjusted pressure, salinity and temperature flags. Use delayed-mode adjusted oxygen with flag 1. Flag 2 is a separate sensitivity sample. See the [Argo quality guidance](https://argo.ucsd.edu/data/how-to-use-argo-files/).
- [Krahmann, Gerd (2014). Physical oceanography during METEOR cruise M90. GEOMAR, PANGAEA.](https://doi.org/10.1594/PANGAEA.830245) Exclude the first two CTD stations. The source warns of uncertainty below 3 µmol/kg.
- [Bange, Hermann W (2013). Physical oceanography measured on water bottle samples during METEOR cruise M91. GEOMAR, PANGAEA.](https://doi.org/10.1594/PANGAEA.817220) Use numeric Winkler oxygen values only.
- [US GEOTRACES GP16 ODF bottle data, BCO-DMO, version 1 (2014), CC BY 4.0](https://doi.org/10.26008/1912/bco-dmo.503145.1). Require WOCE flag 2 for bottle, oxygen and CTD salinity. This supplemental check uses cruise data whose repository entry notes incomplete validation.

## Reproduction

Use the pilot worktree and existing frozen [historical archive](oxygen_historical_validation.md). No GRIT connection is needed. The ignored local cache includes the environment, profile files, extracted measurements, matches, scores and interactive report.

```sh
p=scripts/tools/oxygen_pilot
out=cache/oxygen_observations
py="$out/env/bin/python"
"$py" -B "$p/observation_profiles.py" "$out"
"$py" -B "$p/validate_observations.py" "$out"
"$py" -B "$p/observation_report.py" "$out"
O2_OBS="$out" O2_HISTORY=cache/oxygen_history O2_SAMPLES=cache/oxygen_pilot/samples.csv "$py" -B -m unittest discover -s "$p" -v
```

For a fresh cache create a Python environment with NumPy, gsw 3.6.23 and netCDF4 1.7.6. Fetch these public files before the local steps. The index and delayed-mode files can change. Compare with the recorded hashes and document any revisions.

```sh
mkdir -p "$out/floats"
curl -fsSL https://data-argo.ifremer.fr/argo_synthetic-profile_index.txt.gz -o "$out/argo.gz"
"$py" -B "$p/observation_profiles.py" "$out" --inventory > "$out/floats.txt"
while read -r name; do
    id=${name#*/}
    curl -fsSL "https://data-argo.ifremer.fr/dac/$name/${id}_Sprof.nc" -o "$out/floats/$id.nc" || break
done < "$out/floats.txt"
curl -fsSL 'https://doi.pangaea.de/10.1594/PANGAEA.830245?format=textfile' -o "$out/m90.tab"
curl -fsSL 'https://doi.pangaea.de/10.1594/PANGAEA.817220?format=textfile' -o "$out/m91.tab"
curl -fsSL https://erddap.bco-dmo.org/erddap/tabledap/bcodmo_dataset_503145.csv -o "$out/odf.csv"
(cd "$out" && shasum -a 256 -c ../../scripts/tools/oxygen_pilot/observation_inputs.sha256)
```
