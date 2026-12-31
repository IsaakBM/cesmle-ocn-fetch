<img align="right" src="docs/assets/save-the-blue-five-logo.png" width="150" alt="Save The Blue Five">

# Ocean downscaling for Save The Blue Five

**How do projected ocean conditions differ from the 2006–2014 baseline at a given location and depth?**
This project combines CMIP6 changes with finer ocean reanalysis and hindcast fields.
For each result we need to trace the contributing model members, spatial support,
units and uncertainty back to the source months.

Start with the [product inventory](data/manifests/paper_products.csv) for methods,
inputs, units and unresolved decisions. The inventory describes **11 intended
delivery fields** and one diagnostic. Scientific validation and publication remain open.

## From source to result

| Result | Inputs and route | Check before use |
| --- | --- | --- |
| Physical fields at 0.05° | [GLORYS](scripts/runners/glorys/) and [CMIP6 changes](scripts/runners/ipcc_esgf/) for `thetao`, `so`, `uo`, `vo`, `zos`, `mlotst` and `siconc` | Match depths for the first four. Check surface units, ice range, wet masks and coastal support. |
| Biogeochemistry at 0.05° and 0.25° | [Hindcast](scripts/runners/global_ocean_biogeochemistry_hindcast/) and [coastal transfer](scripts/runners/ipcc_esgf_to_hindcast/) for `o2`, `chl` and `ph` | Preserve the pilot’s paired oxygen correction. Resolve chlorophyll conversion, log-ratio exclusions and pH convention before use. |
| Current speed at 0.05° | [Per-member derivation](scripts/tools/derive_current_speed_products.sh) from aligned `uo` and `vo` | Verify orientation. Whole-window speed and the mean of monthly magnitudes answer different questions. |
| Model spread and delivery | [Ensembles](scripts/tools/build_ocean_downscaling_ensemble_products.sh) and [product runners](scripts/runners/products/) | Check cellwise counts, sample SD with divisor n−1, flags, missing values and decoded exports. |

`zooc` ends at the 1° change diagnostic. The proposed delivery includes NetCDF,
GeoTIFF and Parquet. Shiny COGs cover only whole-window 0.05° fields and exclude counts.
Keep native depth centres through 600 m distinct from older layer averages.

## Monthly And Seasonal Product Design

The five configurations are CNRM-ESM2-1, IPSL-CM6A-LR, MPI-ESM1-2-HR,
MPI-ESM1-2-LR and UKESM1-0-LL. The two MPI configurations share a model family.
Compare ssp126, ssp245 and ssp585 over 2030–2040, 2050–2060 and 2090–2100.
Check complete calendar coverage before averaging. DJF takes December from the
previous year. See the [period definitions](docs/pipeline_reference.md#monthly-and-seasonal-product-design)
and [source selection](data/manifests/README.md).

## Rehearse a paper selection offline

From a full local checkout with Python 3 and the reviewed Git history, run

```bash
python3 -IB scripts/ocean_pipeline.py workflow \
    --node-table "${PAPER_NODE_TABLE:?Select the saved Step 16 CSV}" \
    --variable so --model IPSL-CM6A-LR --scenario ssp245 \
    --window 2050-2060 --resolution 0p05 --periods whole,DJF
```

The [offline workflow](docs/ocean_pipeline.md) needs the local frozen environment
checkout and the saved node table. It resolves catalogue months, then rehearses
processing and delivery using synthetic records. Repeat the command to verify
and resume the same selection. Use `graph` in place of `workflow` for a read-only
file and dependency list. No scientific data are generated or published.
For the inventory alone, run `python3 -IB tests/test_paper_products.py -v`.

## Find the workflow

- [Workflow test guide](tests/README.md) separates local checks from scientific validation.
- [Script map](scripts/README.md) identifies active routes, site tools and historical runners.
- [Methods and operational reference](docs/pipeline_reference.md) preserves the original detailed guide.
- [Review status](docs/README.md) covers branch differences, legacy paths and deferred decisions.
- [Validation and release](docs/pipeline_validation_and_release.md) describes checks for the data paper.

Full datasets reside on managed storage. Verify provider access, versions, redistribution
terms and artwork permissions separately from the [MIT code licence](LICENSE).
Isaac Brito-Morales leads the scientific work. OpenAI Codex assisted with repository
organization, documentation, inventory checks and the offline simulator.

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
<summary>Historical GLORYS safeguard fixture · manual operation</summary>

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
