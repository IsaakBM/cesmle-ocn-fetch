<img align="right" src="docs/assets/save-the-blue-five-logo.png" width="104" alt="Save The Blue Five">

# Ocean downscaling for Save The Blue Five

**How might temperature and oxygen change at the depths where marine species live?**

Save The Blue Five is developing global ocean projections to help marine
ecologists compare conditions where species have been recorded, across
seasons and down to 600 m where data allow. For example, conservation
teams could compare warming near the surface with warming at the depths
where green turtles feed to decide where to monitor water temperature.

**Data paper in preparation.** You can inspect the [11 planned variables](#what-the-projections-cover)
and [source catalogues](data/manifests/README.md) now. The projected grids
await validation and release.

[Interpret a projection](docs/ocean-projections.md#interpret-a-projection)
· [Find source data](docs/ocean-projections.md#data-availability-citation-and-rights)
· [Explore the code](scripts/README.md)
· [Check viewer coverage](docs/ocean-projections.md#what-the-viewer-can-show)
· [Cite the work](docs/ocean-projections.md#how-to-cite-this-work)

<a id="from-the-two-model-runs-to-a-salinity-estimate"></a>
## From a climate model to a local projection

For salinity, we compare each model’s future and historical averages at
the same depth and season. We map the difference onto a finer grid and
add it to the local salinity baseline.

![Salinity example. The 2006–2014 local baseline plus the climate model’s change gives a 2050–2060 projection.](docs/assets/salinity-downscaling.svg)

*Schematic coastline. The fine grid preserves local detail in the 2006–2014 baseline. The climate model still limits the detail of the projected change.*

<a id="from-source-to-result"></a>
<a id="monthly-and-seasonal-product-design"></a>
## What the projections cover

| Field group | Planned variables |
| --- | --- |
| Water column | Temperature, salinity, dissolved oxygen, chlorophyll and pH |
| Currents | Two horizontal velocity components. Speed is planned for full periods only. |
| Surface and upper ocean | Sea surface height, sea ice fraction and mixed-layer thickness |

- **Resolution** · Global 0.05° grid, with an additional 0.25° grid for oxygen, chlorophyll and pH.
- **Time** · Compare 2030–2040, 2050–2060 or 2090–2100 with 2006–2014. Plans for most fields include monthly, seasonal and full-period averages.
- **Scenarios** · Five CMIP6 climate model configurations under SSP1-2.6, SSP2-4.5 and SSP5-8.5.

<details>
<summary>Which climate models contribute?</summary>

The five configurations are CNRM-ESM2-1, IPSL-CM6A-LR, MPI-ESM1-2-HR,
MPI-ESM1-2-LR and UKESM1-0-LL. The two MPI configurations share a model
family. The number of contributors can vary by location.
[Interpret model counts and spread](docs/ocean-projections.md#monthly-and-seasonal-product-design).

</details>

<a id="trace-one-field-from-the-catalogue"></a>
## Why does the 2050 season start in 2049?

We name each December–February season after its January. The first
season in the 2050–2060 projection therefore needs **December 2049**,
January 2050 and February 2050.

To check this without downloading ocean data, open the [field inventory](data/manifests/paper_products.csv), find
salinity (`so`) and look for `2049-12` in `djf_decembers`.
[Trace the two source files](docs/ocean-projections.md#trace-one-field-from-the-catalogue)
or [check units and depth coverage](docs/ocean-projections.md#from-source-to-result).

<a id="data-availability-citation-and-rights"></a>
## Data access and citation

The [access guide](docs/ocean-projections.md#data-availability-citation-and-rights)
points to ESGF and Copernicus Marine. The full grids are held separately.
The planned Shiny viewer has no confirmed public link here.

Record the [code revision and source datasets](docs/ocean-projections.md#how-to-cite-this-work)
you use. The paper citation and permanent data identifier are pending.
We welcome citation of the paper when available. This is voluntary.

Isaac Brito-Morales leads the scientific work. OpenAI Codex assisted with
repository organisation, documentation, the diagram and offline checks.

The [MIT licence](LICENSE) covers project code and documentation, including
frozen scripts with earlier notices. [Reuse terms](docs/ocean-projections.md#credits-and-reuse)
for data and artwork are separate.

<a id="rehearse-a-paper-selection-offline"></a>
<a id="find-the-workflow"></a>
<details>
<summary>Workflow checks, technical documentation and historical examples</summary>

- [Script map](scripts/README.md) identifies active workflows and historical runners.
- [Workflow test guide](tests/README.md) distinguishes local checks from scientific tests.
- [Methods and operational reference](docs/pipeline_reference.md) preserves the original detailed guide. Some examples submit jobs or replace files.
- [Review status](docs/README.md) records unresolved scientific and release decisions.
- [Offline checks and restricted rehearsal](docs/ocean-projections.md#rehearse-a-paper-selection-offline) explain what can be verified without scientific data.
- [Scientific validation and release](docs/pipeline_validation_and_release.md) describes the evidence needed for the data paper.

<details>
<summary>Previous guide sections and bookmarks</summary>

- <a id="read-this-first"></a>[Read This First](docs/pipeline_reference.md#read-this-first)
- <a id="current-end-to-end-workflow-map"></a>[Current End-To-End Workflow Map](docs/pipeline_reference.md#current-end-to-end-workflow-map)
- <a id="required-temporal-coverage"></a>[Required temporal coverage](docs/pipeline_reference.md#required-temporal-coverage)
- <a id="monthly-changes-downscaling-and-current-speed"></a>[Monthly changes, downscaling, and current speed](docs/pipeline_reference.md#monthly-changes-downscaling-and-current-speed)
- <a id="monthly-and-seasonal-ensemble-products"></a>[Monthly and seasonal ensemble products](docs/pipeline_reference.md#monthly-and-seasonal-ensemble-products)
- <a id="purpose"></a>[Purpose](docs/pipeline_reference.md#purpose)
- <a id="validation-and-release-safeguards"></a>[Validation and release safeguards](docs/pipeline_reference.md#validation-and-release-safeguards)
- <a id="current-model-selection-in-product-processing"></a>[Current-model selection in product processing](docs/pipeline_reference.md#current-model-selection-in-product-processing)
- <a id="daily-inputs-and-protected-preparation-outputs"></a>[Daily inputs and protected preparation outputs](docs/pipeline_reference.md#daily-inputs-and-protected-preparation-outputs)
- <a id="protected-layer-depth-and-delivery-writes"></a>[Protected layer, depth, and delivery writes](docs/pipeline_reference.md#protected-layer-depth-and-delivery-writes)
- <a id="planned-adjustment-sequence"></a>[Planned adjustment sequence](docs/pipeline_reference.md#planned-adjustment-sequence)
- <a id="operational-order-for-a-new-model"></a>[Operational order for a new model](docs/pipeline_reference.md#operational-order-for-a-new-model)
- <a id="release-evidence-for-the-data-paper"></a>[Release evidence for the data paper](docs/pipeline_reference.md#release-evidence-for-the-data-paper)
- <a id="monthly-coverage-validation-before-climatology"></a>[Monthly coverage validation before climatology](docs/pipeline_reference.md#monthly-coverage-validation-before-climatology)
- <a id="code-lifecycle"></a>[Code lifecycle](docs/pipeline_reference.md#code-lifecycle)
- <a id="repository-layout"></a>[Repository Layout](docs/pipeline_reference.md#repository-layout)
- <a id="repository-philosophy"></a>[Repository Philosophy](docs/pipeline_reference.md#repository-philosophy)
- <a id="architecture-and-script-roles"></a>[Architecture And Script Roles](docs/pipeline_reference.md#architecture-and-script-roles)
- <a id="scriptscore"></a>[`scripts/core/`](docs/pipeline_reference.md#scriptscore)
- <a id="scriptsrunners"></a>[`scripts/runners/`](docs/pipeline_reference.md#scriptsrunners)
- <a id="scriptstools"></a>[`scripts/tools/`](docs/pipeline_reference.md#scriptstools)
- <a id="legacyscriptsslurm"></a>[`legacy/scripts/slurm/`](docs/pipeline_reference.md#legacyscriptsslurm)
- <a id="common-processing-stages"></a>[Common Processing Stages](docs/pipeline_reference.md#common-processing-stages)
- <a id="1-monthly-preparation--grid-harmonization"></a>[1. Monthly Preparation / Grid Harmonization](docs/pipeline_reference.md#1-monthly-preparation--grid-harmonization)
- <a id="2-vertical-interpolation-to-glorys-levels"></a>[2. Vertical Interpolation To GLORYS Levels](docs/pipeline_reference.md#2-vertical-interpolation-to-glorys-levels)
- <a id="3-climatology-windows"></a>[3. Climatology Windows](docs/pipeline_reference.md#3-climatology-windows)
- <a id="many-monthly-files"></a>[Many monthly files](docs/pipeline_reference.md#many-monthly-files)
- <a id="long-monthly-time-series-files"></a>[Long monthly time-series files](docs/pipeline_reference.md#long-monthly-time-series-files)
- <a id="4-later-downscaling-stages"></a>[4. Later Downscaling Stages](docs/pipeline_reference.md#4-later-downscaling-stages)
- <a id="current-workflow-families"></a>[Current Workflow Families](docs/pipeline_reference.md#current-workflow-families)
- <a id="glorys"></a>[GLORYS](docs/pipeline_reference.md#glorys)
- <a id="retained-scratch-inputs-for-monthly-and-seasonal-production"></a>[Retained scratch inputs for monthly and seasonal production](docs/pipeline_reference.md#retained-scratch-inputs-for-monthly-and-seasonal-production)
- <a id="cesm-retained-reproduction-workflow"></a>[CESM (retained reproduction workflow)](docs/pipeline_reference.md#cesm-retained-reproduction-workflow)
- <a id="global-ocean-biogeochemistry-hindcast"></a>[Global Ocean Biogeochemistry Hindcast](docs/pipeline_reference.md#global-ocean-biogeochemistry-hindcast)
- <a id="ipcc--esgf"></a>[IPCC / ESGF](docs/pipeline_reference.md#ipcc--esgf)
- <a id="ipcc--esgf-to-trusted-baselines"></a>[IPCC / ESGF To Trusted Baselines](docs/pipeline_reference.md#ipcc--esgf-to-trusted-baselines)
- <a id="coastal-fill-variant-of-the-final-addition-step"></a>[Coastal-fill variant of the final addition step](docs/pipeline_reference.md#coastal-fill-variant-of-the-final-addition-step)
- <a id="curated-product-pipeline"></a>[Curated Product Pipeline](docs/pipeline_reference.md#curated-product-pipeline)
- <a id="curated-3d-product-tree"></a>[Curated 3D product tree](docs/pipeline_reference.md#curated-3d-product-tree)
- <a id="original-derived-hindcast-baseline-005-tree"></a>[Original Derived Hindcast Baseline 0.05 Tree](docs/pipeline_reference.md#original-derived-hindcast-baseline-005-tree)
- <a id="glorys-coast-hindcast-baseline-005-tree"></a>[GLORYS-Coast Hindcast Baseline 0.05 Tree](docs/pipeline_reference.md#glorys-coast-hindcast-baseline-005-tree)
- <a id="curated-depth-layer-netcdf-tree"></a>[Curated depth-layer NetCDF tree](docs/pipeline_reference.md#curated-depth-layer-netcdf-tree)
- <a id="curated-pelagic-zone-netcdf-tree"></a>[Curated pelagic-zone NetCDF tree](docs/pipeline_reference.md#curated-pelagic-zone-netcdf-tree)
- <a id="curated-parquet-trees"></a>[Curated Parquet trees](docs/pipeline_reference.md#curated-parquet-trees)
- <a id="curated-layer-and-pelagic-geotiff-trees"></a>[Curated layer and pelagic GeoTIFF trees](docs/pipeline_reference.md#curated-layer-and-pelagic-geotiff-trees)
- <a id="shiny-viewer-sample-geotiff-staging-tree"></a>[Shiny-viewer sample GeoTIFF staging tree](docs/pipeline_reference.md#shiny-viewer-sample-geotiff-staging-tree)
- <a id="shiny-viewer-sample-cog-staging-tree"></a>[Shiny-viewer sample COG staging tree](docs/pipeline_reference.md#shiny-viewer-sample-cog-staging-tree)
- <a id="curated-by-depth-netcdf-and-geotiff-trees"></a>[Curated by-depth NetCDF and GeoTIFF trees](docs/pipeline_reference.md#curated-by-depth-netcdf-and-geotiff-trees)
- <a id="curated-by-depth-csv-tree"></a>[Curated by-depth CSV tree](docs/pipeline_reference.md#curated-by-depth-csv-tree)
- <a id="download-and-utility-scripts"></a>[Download And Utility Scripts](docs/pipeline_reference.md#download-and-utility-scripts)
- <a id="example-output-patterns"></a>[Example Output Patterns](docs/pipeline_reference.md#example-output-patterns)
- <a id="monthly-preparation-outputs"></a>[Monthly preparation outputs](docs/pipeline_reference.md#monthly-preparation-outputs)
- <a id="vertical-interpolation-outputs"></a>[Vertical interpolation outputs](docs/pipeline_reference.md#vertical-interpolation-outputs)
- <a id="climatology-outputs"></a>[Climatology outputs](docs/pipeline_reference.md#climatology-outputs)
- <a id="delta-outputs"></a>[Delta outputs](docs/pipeline_reference.md#delta-outputs)
- <a id="downscaled-outputs"></a>[Downscaled outputs](docs/pipeline_reference.md#downscaled-outputs)
- <a id="expected-cluster-paths"></a>[Expected Cluster Paths](docs/pipeline_reference.md#expected-cluster-paths)
- <a id="software-assumptions"></a>[Software Assumptions](docs/pipeline_reference.md#software-assumptions)
- <a id="methodological-assumptions"></a>[Methodological Assumptions](docs/pipeline_reference.md#methodological-assumptions)
- <a id="next-steps-for-future-statistical-improvements"></a>[Next Steps For Future Statistical Improvements](docs/pipeline_reference.md#next-steps-for-future-statistical-improvements)
- <a id="important-current-distinctions"></a>[Important Current Distinctions](docs/pipeline_reference.md#important-current-distinctions)

</details>

<details>
<summary>Historical GLORYS example · replaces an existing file if run</summary>

**For reference only.** The existing safeguard test reads this exact example.
It can replace a prepared file. Keep it out of the offline checks.

Existing prepared files are not changed by a Git update or a climatology
resubmission. Repacking is **not required for scratch staging**. If a separate
storage-layout conversion is warranted for repeated future use, it can be done
with installed CDO as below; its full read/write and comparison cost must be
included when deciding whether to convert inputs:

```bash
# Run on a compute allocation, with no active readers/writers of this input.
# Use an actual existing prepared-file path; retain its production filename.
file="/home/SB5/reanalysis/glorys12v1/monthly_0p05/so/parts/glorys12v1_so_200602.monmean.0p05.nc"
(
  set -euo pipefail
  mkdir "${file}.lock"
  work=""
  trap '[[ -z "$work" ]] || rm -rf -- "$work"; rmdir -- "${file}.lock"' EXIT
  work="$(mktemp -d "${file}.rechunk.XXXXXX")"
  cdo -L -O -f nc4c -k auto copy "$file" "$work/output.nc"
  # Integrity checks, not a throughput benchmark. diffn reads scientific data.
  cdo -L -s diffn "$file" "$work/output.nc"
  python3 - "$file" "$work/output.nc" so <<'PY'
import sys
import netCDF4 as nc
import numpy as np

source, target, name = sys.argv[1:]
with nc.Dataset(source) as before, nc.Dataset(target) as after:
    original, replacement = before.variables[name], after.variables[name]
    assert original.dimensions == replacement.dimensions
    assert original.shape == replacement.shape and original.dtype == replacement.dtype
    assert original.units == replacement.units
    np.testing.assert_equal(original._FillValue, replacement._FillValue)
    for coordinate in ('depth', 'lat', 'lon'):
        np.testing.assert_array_equal(before.variables[coordinate][:], after.variables[coordinate][:])
    old_time, new_time = before.variables['time'], after.variables['time']
    calendar = getattr(old_time, 'calendar', 'standard')
    assert calendar == getattr(new_time, 'calendar', 'standard')
    np.testing.assert_array_equal(
        nc.num2date(old_time[:], old_time.units, calendar),
        nc.num2date(new_time[:], new_time.units, calendar))
    for attribute in ('bounds', 'climatology'):
        if attribute in old_time.ncattrs():
            np.testing.assert_array_equal(
                nc.num2date(before.variables[getattr(old_time, attribute)][:], old_time.units, calendar),
                nc.num2date(after.variables[getattr(new_time, attribute)][:], new_time.units, calendar))
    chunks = replacement.chunking()
    assert isinstance(chunks, list) and chunks[:2] == [1, 1]
    assert chunks[2] > 1 and chunks[3] == replacement.shape[3]
print('PASS: values, missing values, coordinates, dates, and chunk layout checked')
PY
  mv -f -- "$work/output.nc" "$file"
  echo "[REPACKED] $file"
)
```

</details>

</details>
