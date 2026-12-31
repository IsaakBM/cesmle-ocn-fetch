<img align="right" src="docs/assets/save-the-blue-five-logo.png" width="120" alt="Save The Blue Five">

# Ocean downscaling for Save The Blue Five

**How might future ocean conditions at a given location and depth differ from the 2006–2014 baseline?**
The Save The Blue Five workflow applies changes from CMIP6 climate models to finer ocean
reanalysis and hindcast fields. A fine output grid preserves local baseline
detail. The original model resolution still limits the detail in the projected change.

**Data paper in preparation.** The [product inventory](data/manifests/paper_products.csv)
describes 11 proposed delivery fields and one diagnostic. This development
version includes source catalogues, code and checks. Scientific validation
and release of the gridded collection are still pending.

## Trace one field from the catalogue

Suppose you need **sea water salinity** (`so`) at a GLORYS depth for
**2050–2060 under SSP2-4.5**. For IPSL-CM6A-LR, the inventory selects member
`r1i1p1f1` on the model’s native grid (`gn`). You need both the historical
and scenario runs to estimate the change.

December–February (DJF) seasons take the year of January. DJF 2050 begins
in **December 2049** and DJF 2006 begins in **December 2005**. Including both
whole-window and DJF means requires these [CMIP6 catalogue records](data/manifests/ipcc_esgf_nci_cmip6_ocean_plus_siconc_wget_manifest.csv).

| Experiment | Months to select and source record |
| --- | --- |
| `historical` | **Dec 2005 – Dec 2014** from Jan 1950 – Dec 2014. Version `v20180803`, SHA-256 prefix `72a35bcf8533`. |
| `ssp245` | **Dec 2049 – Dec 2060** from Jan 2015 – Dec 2100. Version `v20190119`, SHA-256 prefix `70b0fc97e7f2`. |

From the repository root, run this check in Bash or zsh with Python 3.9+.
It reads only the tracked CSV, needs no login and writes no files.

```bash
python3 -IB - <<'PY'
import csv
from pathlib import Path

catalogue = Path("data/manifests/ipcc_esgf_nci_cmip6_ocean_plus_siconc_wget_manifest.csv")
windows = {"historical": ("200512", "201412"), "ssp245": ("204912", "206012")}
with catalogue.open(newline="", encoding="utf-8") as stream:
    for row in csv.DictReader(stream):
        experiment = row["experiment_id"]
        prefix = f"so_Omon_IPSL-CM6A-LR_{experiment}_r1i1p1f1_gn_"
        if experiment not in windows or not row["filename"].startswith(prefix):
            continue
        first, last = Path(row["filename"]).stem.split("_")[-1].split("-")
        start, end = windows[experiment]
        if first <= start and last >= end:
            print(row["filename"], row["url"].split("/")[-2], row["checksum"][:12])
PY
```

Expect **two lines**, one per experiment. Compare the versions and checksum
prefixes. These identify catalogue entries. To verify downloaded files, use
the full SHA-256 values, then check the decoded calendar for missing or
duplicate months.

### From the two model runs to a salinity estimate

1. Match the model fields to GLORYS depth levels. For this member,
   [calculate the change](scripts/core/delta_from_climatologies.slurm.sh)
   by subtracting the 2006–2014 salinity climatology from the 2050–2060
   climatology. For a DJF projection, use DJF in both windows.
2. Remap the change to the 0.05° grid and [add it to the matching GLORYS12v1 baseline](scripts/runners/ipcc_esgf_to_hindcast/run_add_anomaly_to_baseline_with_coastal_fill.sh)
   for 2006–2014. The baseline dataset is `cmems_mod_glo_phy_my_0.083deg_P1D-m`.
3. Check the salinity convention in both sources. The inventory treats
   `0.001` and `1e-3` as equivalent unit labels. The workflow clips
   negative salinity to zero. Inspect wet cells near the coast for filling and
   clipping, and keep missing values distinct from genuine zeros.

## From source to result

The proposed global products use a regular
[0.05° grid](scripts/runners/glorys/run_temporal_aggregate_regrid.sh)
with 7,200 longitudes and 3,601 latitudes. Ocean coverage varies with
depth and the wet mask. The [source selection guide](data/manifests/README.md)
explains the inventory columns, inputs and open questions.

| Field and intended output units | Spatial support and interpretation |
| --- | --- |
| Potential temperature `thetao` (°C), salinity `so` (0.001), currents `uo` and `vo` (m s⁻¹) | [GLORYS](scripts/runners/glorys/) depth levels at 0.05°. Keep the signed velocity components and check grid orientation. |
| Sea surface height `zos` (m), mixed-layer thickness `mlotst` (m), sea ice fraction `siconc` (0–1) | Two-dimensional fields at 0.05°. Convert ice changes from percentage points to fractions before addition. |
| Dissolved oxygen `o2` (mmol m⁻³), chlorophyll `chl` (mg m⁻³), `ph` (dimensionless) | [Biogeochemical hindcast](scripts/runners/global_ocean_biogeochemistry_hindcast/) with [coastal transfer](scripts/runners/ipcc_esgf_to_hindcast/). Proposed grids are 0.05° and 0.25°. The oxygen pilot pairs model history with change. Chlorophyll conversion, log-ratio exclusions and the pH convention need review. |
| Current speed `current_speed` (m s⁻¹) | [Derive speed per member](scripts/tools/derive_current_speed_products.sh) from aligned components at 0.05° before ensemble statistics. Speed from mean components differs from the mean of monthly speeds. |
| Zooplankton carbon `zooc` (mol m⁻³) | Diagnostic change only at 1°. No trusted baseline has been selected for downscaling. |

The proposed [delivery formats](scripts/runners/products/) are NetCDF,
GeoTIFF and Parquet. Individual depth centres through 600 m differ from
historical layer averages. The proposed Shiny viewer uses cloud-optimized
GeoTIFFs (COGs) for whole-window 0.05° fields only and excludes model counts.

## Monthly and seasonal product design

The [CMIP6 workflow](scripts/runners/ipcc_esgf/) covers `ssp126`, `ssp245`
and `ssp585` for 2030–2040, 2050–2060 and 2090–2100. Compare the same
calendar month, complete season or whole window with 2006–2014.
[Period definitions](docs/pipeline_reference.md#monthly-and-seasonal-product-design)
explain the December boundary. The seasonal calculation weights months by
their length in the source calendar, then weights complete season years equally.

The five configurations are CNRM-ESM2-1, IPSL-CM6A-LR, MPI-ESM1-2-HR,
MPI-ESM1-2-LR and UKESM1-0-LL. The two MPI configurations share a model
family. Read each [ensemble](scripts/tools/build_ocean_downscaling_ensemble_products.sh)
mean with its cellwise `model_count`. Sample standard deviation uses
`n − 1` and requires at least two valid contributors. It describes spread
among these configurations. A cell with one contributor is a single
projection. For chlorophyll, check the log-ratio quality mask before
interpreting a low count.

## Rehearse a paper selection offline

**Inventory checks.** With Python 3.9+ and local Git history containing
`2ac961f` and `6fe074f`, run `python3 -IB tests/test_paper_products.py -v`.
This checks inventory and source relationships. Review any skips for
missing local evidence. The catalogue example above works without that history.

<details>
<summary>Restricted synthetic rehearsal with the private node table</summary>

This requires the separate
`scientific-computing-environments` checkout with the frozen Pixi environment
and launcher records, plus the private Step 16 node table. Follow the
[offline workflow](docs/ocean_pipeline.md) to set `PAPER_NODE_TABLE` before
running this command from the repository root.

```bash
python3 -IB scripts/ocean_pipeline.py workflow \
    --node-table "${PAPER_NODE_TABLE:?Select the saved Step 16 CSV}" \
    --variable so --model IPSL-CM6A-LR --scenario ssp245 \
    --window 2050-2060 --resolution 0p05 --periods whole,DJF
```

A complete rehearsal reports 13 verified synthetic tasks for the two periods.
It writes temporary checkpoints. Repeat the command to verify and resume the
same attempt, or replace `workflow` with `graph` for a read-only plan.
Neither action submits jobs or calculates salinity. Oxygen, chlorophyll,
pH and current speed remain blocked from rehearsal pending scientific review.

</details>

**Scientific validation.** A release requires checks on the actual files,
including coordinates, units, masks, model support and decoded exports
against their NetCDF sources. See the [validation and release procedure](docs/pipeline_validation_and_release.md).

## Data availability, citation and rights

The repository supplies source identifiers, catalogue URLs and checksums.
The full inputs and derived grids reside on managed storage outside this
checkout. Obtain model files through ESGF and the reanalysis and hindcast
through Copernicus Marine under the relevant provider terms. The [GLORYS downloader](scripts/bash/download_GLORYS_parallel.sh)
requires a Copernicus Marine login. Catalogue URLs can change.

For work using this development version, record `cesmle-ocn-fetch` and the
exact software revision (`git rev-parse HEAD`). Cite the source datasets
separately using their provider records, versions, experiments and members.
This checkout has no confirmed paper citation or archived data identifier.
The version `v1.0.0` in the offline guide refers to the computing environment.
If this work supports your research, please cite the associated data paper
when it becomes available. This request is voluntary.

The [MIT licence](LICENSE) covers the project's own code and associated
documentation, including the project's frozen oxygen scripts. Some headers
retain an older request for permission to distribute or reuse the code.
Changing those files would alter checksums used for reproducibility and
recovery. The MIT licence grants that permission without a separate request.
Keep the copyright and permission notices as the licence requires.

Third-party materials remain subject to their own terms.
Check data redistribution terms and permission to reuse the Save The Blue
Five logo separately.

Isaac Brito-Morales leads the scientific work. OpenAI Codex assisted with
repository organization, documentation, inventory checks and the offline
simulator.

## Find the workflow

- [Script map](scripts/README.md) identifies active workflows and historical runners.
- [Workflow test guide](tests/README.md) distinguishes local checks from scientific tests.
- [Methods and operational reference](docs/pipeline_reference.md) preserves the original detailed guide. Some examples submit jobs or replace files.
- [Review status](docs/README.md) records unresolved scientific and release decisions.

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
