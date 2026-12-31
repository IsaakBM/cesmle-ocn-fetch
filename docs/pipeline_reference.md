> **Historical workflow reference · main at 2ac961f**
> The complete former [project guide](../README.md) follows. Paths in examples assume the repository root. See the [workflow status](README.md) before using any example. Historical commands can change data or submit work.

<table>
  <tr>
    <td valign="top">
      <h1>Ocean Downscaling And Delivery Pipeline</h1>
  </td>
    <td valign="top" align="right">
      <img src="../docs/assets/save-the-blue-five-logo.png" alt="Save The Blue Five logo" width="260">
    </td>
  </tr>
</table>

This repository contains HPC batch workflows for preparing, vertically matching,
downscaling, organizing, and exporting ocean model products across multiple
workflow families.

The repository itself is lightweight. It stores scripts, helpers, and
documentation. The actual NetCDF inputs, intermediate products, and final
outputs live on cluster filesystems such as `/home/SB5`,
`/home/sandbox-sparc`, and scratch space.

## Read This First

The easiest way to understand the repository is to read it in this order:

1. **Purpose and architecture**
   - what the repository produces
   - how `core`, `runners`, and `tools` divide responsibilities
2. **Common processing stages**
   - monthly preparation
   - vertical interpolation
   - climatology windows
   - delta and anomaly addition
3. **Workflow families**
   - GLORYS baseline
   - hindcast baseline
   - IPCC/ESGF to hindcast downscaling
   - historical CESM to GLORYS reproduction workflow
4. **Curated product pipeline**
   - organize final products
   - create fine layers
   - create pelagic layers
   - export parquet, GeoTIFF, or CSV outputs

If you only need the current logic, focus first on:

- [Monthly And Seasonal Product Design](#monthly-and-seasonal-product-design)
- [Architecture And Script Roles](#architecture-and-script-roles)
- [Common Processing Stages](#common-processing-stages)
- [Current Workflow Families](#current-workflow-families)
- [Curated Product Pipeline](#curated-product-pipeline)
- [Validation and release safeguards](#validation-and-release-safeguards)
- [Pipeline validation and release procedure](../docs/pipeline_validation_and_release.md)

## Current End-To-End Workflow Map

At the highest level, the repository has two kinds of workflows:

1. **Scientific production workflows**
   - build trusted present-day baseline climatologies
   - build model-specific climatological change fields
   - add those change fields to the trusted baseline
   - write final downscaled NetCDF products

2. **Curated delivery workflows**
   - reorganize final NetCDF outputs into delivery trees
   - aggregate depth-layer or pelagic products
   - export delivery-ready parquet, GeoTIFF, or CSV products

The current scientific branches are:

- `glorys/`
  - prepares the GLORYS baseline products
- `global_ocean_biogeochemistry_hindcast/`
  - prepares the hindcast baseline products
- `ipcc_esgf/`
  - prepares IPCC/ESGF monthly products, climatologies, and change fields
- `ipcc_esgf_to_hindcast/`
  - adds IPCC/ESGF change fields to the configured trusted baseline
    (`GLORYS` for physics/sea-ice and hindcast for BGC)

The retired CESM/RCP85 reproduction runners are preserved under
`legacy/deprecated/scripts/runners/cesm_to_glorys/`, outside the active pipeline.

The current CMIP6/IPCC expansion targets five first-member model branches:
`CNRM-ESM2-1`, `IPSL-CM6A-LR`, `MPI-ESM1-2-HR`, `MPI-ESM1-2-LR`, and
`UKESM1-0-LL`. It covers `historical`, `ssp126`, `ssp245`, and `ssp585`,
with a `2006-2014` historical baseline and future windows `2030-2040`,
`2050-2060`, and `2090-2100`. The 3D stack is `thetao`, `so`, `ph`, `o2`,
`chl`, `uo`, `vo`, and `zooc`; 2D diagnostic or sea-ice layers are `zos`,
`mlotst`, and `siconc`. The anomaly-add target is split by trusted baseline:
`thetao`, `so`, `uo`, `vo`, `zos`, `mlotst`, and `siconc` use GLORYS;
`chl`, `o2`, and `ph` use the GLORYS-coast hindcast; `zooc` stops at delta
until a trusted present-day baseline is defined.

`MPI-ESM1-2-HR` and `MPI-ESM1-2-LR` are handled as separate CMIP6 source
branches, but interpreted as related configurations of the MPI-ESM1.2 model
family rather than fully independent models.

## Monthly And Seasonal Product Design

The accepted whole-window climatologies remain a separate product family. The
monthly and seasonal branches extend the pipeline with calendar-month and
complete-season climatologies while retaining the same source preparation,
vertical matching, change-field, downscaling, ensemble, validation, and delivery
stages.

### Required temporal coverage

Monthly products contain exactly twelve published climatology fields, January
through December. There is no thirteenth monthly product. Seasonal DJF needs the
December immediately before the first named season year, so that month must be
present in the prepared inputs even though it is not published separately.

| Product window | Published monthly source months | Additional DJF boundary | Complete input coverage retained |
| --- | --- | --- | --- |
| Baseline `2006-2014` | January 2006–December 2014 | December 2005 | December 2005–December 2014 |
| Future `2030-2040` | January 2030–December 2040 | December 2029 | December 2029–December 2040 |
| Future `2050-2060` | January 2050–December 2060 | December 2049 | December 2049–December 2060 |
| Future `2090-2100` | January 2090–December 2100 | December 2089 | December 2089–December 2100 |

Season years are named by their January year. For example, DJF 2030 is
December 2029 plus January and February 2030. Consequently, seasonal products
for a window ending in 2040 consume source data only through November 2040;
December 2040 remains necessary for the published December monthly climatology.
December 2041 is not required for either product family.

### Monthly changes, downscaling, and current speed

Monthly change fields are calendar-month matched:

```text
future January climatology - historical January climatology
future February climatology - historical February climatology
...
future December climatology - historical December climatology
```

Variables configured for log-ratio change retain that method independently for
each calendar month. Each resulting monthly change field is applied only to the
matching trusted GLORYS or hindcast baseline month. Seasonal climatologies are
then built from complete season years rather than by relabelling a whole-window
mean.

For monthly and seasonal current-speed products, calculate the scalar field at
each monthly timestep before climatological aggregation:

```text
current_speed = sqrt(uo^2 + vo^2)
```

Averaging `uo` and `vo` first and then calculating speed would answer a different
question and is not the method planned for these products.

### Monthly and seasonal ensemble products

Each individual-model monthly or seasonal field feeds three ensemble products:

- ensemble mean;
- sample standard deviation, normalized by `n - 1`;
- valid-model count at each cell.

The model-count field is required because the reviewed UKESM chlorophyll mask
can reduce the number of contributing models locally. A rejected UKESM cell
remains missing; it is not converted to the baseline or a no-change value.

Current anomaly-add and baseline matrix:

| Variable(s) | Source class | Model processing | Delta regrid | Trusted baseline for add | Native add grid | Coastal/wet-mask rule |
| --- | --- | --- | --- | --- | --- | --- |
| `thetao`, `so`, `uo`, `vo` | 3D ocean | vertical interpolation to GLORYS levels, climatology, delta | `0p05` GLORYS grid | GLORYS12v1 | `0p05` GLORYS | baseline finite mask |
| `chl`, `o2`, `ph` | 3D BGC | vertical interpolation to GLORYS levels, climatology, delta | `0p25` hindcast anomaly grid | Global Ocean Biogeochemistry Hindcast, remapped to GLORYS coast | `0p05` GLORYS coast | GLORYS `thetao` wet mask for coastal fill |
| `zos`, `mlotst` | 2D ocean | climatology, delta | `0p05` GLORYS grid | GLORYS12v1 | `0p05` GLORYS | baseline finite mask |
| `siconc` | 2D sea ice | climatology, delta | `0p05` GLORYS grid | GLORYS12v1 | `0p05` GLORYS | baseline finite mask |
| `zooc` | 3D BGC CMIP6 variable | vertical interpolation to GLORYS levels, climatology, delta | none | none configured | stop at delta | add later when a trusted baseline is selected |

The future products use a climatological change-field, or delta-change,
approach. A model-specific change field is calculated from the difference or
ratio between that model's future-period projection climatology and its
historical `2006-2014` reference climatology. That change field is then transferred
onto a trusted present-day target baseline, following the official IPCC-TGICA
[General Guidelines on the Use of Scenario Data](https://web.archive.org/web/20231118225102/https://www.ipcc-data.org/guidelines/TGICA_guidance_sdciaa_v2_final.pdf)
archived from the IPCC Data Distribution Centre
and the projection-focused guidance in Schoeman et al. (2023),
["Demystifying global climate models for use in the life sciences"](https://doi.org/10.1016/j.tree.2023.04.005):

In IPCC scenario-workflow terms, this sits in the statistical downscaling family:
it is not a regional dynamical model or a full empirical-statistical model, but
it is still a complex multi-stage climate/ocean data production pipeline.

```text
additive change field = model future climatology - model historical climatology
additive downscaled projection = trusted target baseline + change field

log-ratio change field = log(model future climatology) - log(model historical climatology)
log-ratio downscaled projection = trusted target baseline * exp(change field)
```

The current curated-product chain is:

1. [run_organize_ocean_downscaling_products.sh](../scripts/runners/products/run_organize_ocean_downscaling_products.sh)
2. [run_derive_current_speed_products.sh](../scripts/runners/products/run_derive_current_speed_products.sh)
3. [run_build_ocean_downscaling_ensemble_products.sh](../scripts/runners/products/run_build_ocean_downscaling_ensemble_products.sh)
4. [run_aggregate_ocean_downscaling_products_fine_layers.sh](../scripts/runners/products/run_aggregate_ocean_downscaling_products_fine_layers.sh)
5. [run_aggregate_ocean_downscaling_products_pelagic_layers.sh](../scripts/runners/products/run_aggregate_ocean_downscaling_products_pelagic_layers.sh)
6. [run_export_ocean_downscaling_products_layers_to_parquet.sh](../scripts/runners/products/run_export_ocean_downscaling_products_layers_to_parquet.sh)
7. [run_export_ocean_downscaling_products_pelagic_to_parquet.sh](../scripts/runners/products/run_export_ocean_downscaling_products_pelagic_to_parquet.sh)
8. [run_export_ocean_downscaling_products_layers_to_geotiff.sh](../scripts/runners/products/run_export_ocean_downscaling_products_layers_to_geotiff.sh)
9. [run_export_ocean_downscaling_products_pelagic_to_geotiff.sh](../scripts/runners/products/run_export_ocean_downscaling_products_pelagic_to_geotiff.sh)
10. [run_stage_ocean_downscaling_sample_products.sh](../scripts/runners/products/run_stage_ocean_downscaling_sample_products.sh)

Optional individual-depth products can also be derived from the same curated
3D tree with [run_split_ocean_downscaling_products_by_depth.sh](../scripts/runners/products/run_split_ocean_downscaling_products_by_depth.sh).
Set `MAX_DEPTH_M=600` and `GEOTIFF=yes` to create shallow individual-depth
NetCDF and GeoTIFF products for species workflows.
The resulting depth NetCDF tree can be exported to Parquet with
[run_export_ocean_downscaling_products_depths_to_parquet.sh](../scripts/runners/products/run_export_ocean_downscaling_products_depths_to_parquet.sh).

## Purpose

At a high level, the repository now supports three reusable preparation stages:

1. monthly preparation and horizontal harmonization
2. vertical interpolation to a GLORYS reference grid
3. climatology windows from either monthly files or long time-series files

These stages sit inside the broader production sequence documented above. After
climatologies are computed, later stages include:

4. model-specific change fields between reference and future climatology windows
5. addition of change fields to a trusted present-day baseline
6. final downscaled products

The pipeline then continues through model ensembles, current-speed derivation,
validation, organization, and delivery exports. These stages are reused across
different dataset families:

- GLORYS
- CESM
- Global Ocean Biogeochemistry Hindcast
- IPCC/ESGF products

The key point is that the newer code organization is based on:

- **data structure**
- **processing operation**
- and then **dataset-specific runners** that wire those generic pieces together

So the repository is not organized as “one custom script per dataset.”

## Validation and release safeguards

The existing `scripts/core`, `scripts/tools`, and `scripts/runners` layout and
scientific settings are retained. The [detailed runbook](../docs/pipeline_validation_and_release.md)
provides commands and acceptance checks for a new model and a release.

| Safeguard | Current behavior | What it does not establish |
| --- | --- | --- |
| Monthly coverage | Climatology workers reject missing or duplicate actual months before calculation. | Correct field values or scientific suitability. |
| Spatial compatibility | Delta and coastal-add workers compare dimension sizes, coordinate values/order, units, and vertical-direction metadata. | Equivalent grids through automatic conversion; mismatches require investigation. |
| Download validation | Selected manifest conflicts and empty selections fail; `FAIL_ON_ERROR=yes` by default. | Completeness of a release beyond the selected manifest. |
| Product organization | `STRICT_INPUTS=yes`; identical copies skip, missing files resume, differing copies fail unless `OVERWRITE=yes`. | Whether the selected source is scientifically correct. |
| Product integrity | `FAIL_ON_ISSUE=yes`; empty selections and reported issues fail. | Missing products outside an independently supplied `EXPECTED_FILES` list. |
| Stage coordination | Smoke-helper dependent submissions require successful completed `PREVIOUS_JOB_IDS`; `RUN=yes STEP=all` is rejected. | That operator-supplied IDs belong to the correct inputs; direct runners bypass this coordination. |
| Output preservation | Existing climatology/delta/native-add finals remain until replacement is ready. | A transaction covering every output of a multi-file run. |
| Provenance | The release recorder hashes supplied files and working scripts and records settings/software versions. | A validation certificate or recovery of settings that were never recorded. |

Stricter checks can stop a run that previously continued. A failure needs inspection;
it is not evidence by itself that existing products are incorrect. Do not resolve a
failure by silently filling months, switching members, or converting scientific units.

### Current-model selection in product processing

Organization, layer/depth generation, and CSV/Parquet/GeoTIFF exports now exclude
`cesm_f09_g16` and `legacy_downscaled_rcp85` by default. The exclusions apply in
both runners and tools, including direct inputs inside a `future/<model>` subtree.
Organization also applies them to its old-layout fallback. Existing files are
neither removed nor relocated by this selection change.

`MODELS=auto` (organization) and `FUTURE_MODELS=auto` (delivery) still discover new
models. Use explicit model lists for a reviewed release. Exclusions take precedence
when a model is also explicitly selected. In these organization/delivery scripts,
`EXCLUDE_FUTURE_MODELS` can supply a replacement list; explicitly setting it empty
clears the default exclusions for a deliberate historical operation. Existing audit
and sample-staging interfaces retain their own override semantics.

Baseline products remain selectable; downstream delivery can include `ensemble`.
Ensemble construction and current-speed derivation retain their existing exclusions
and scientific calculations. Job logs report the effective selection settings.

### Daily inputs and protected preparation outputs

GLORYS download skipping now requires complete actual daily timestamps, not a
minimum filename count. The same calendar-aware check runs before daily-to-monthly
averaging in the temporal worker (`INPUT_TIMESTEP=daily`, including the GLORYS
runner, or the existing auto-selected daily mode). Missing, duplicate, mixed-calendar,
out-of-month, unreadable-time, and unsupported-calendar inputs stop processing.
Supported calendars are standard/Gregorian, proleptic Gregorian, Julian, no-leap,
all-leap, and 360-day, including their CF aliases. Existing monthly-input selection
and averaging/regridding settings are retained.

The downloader queues months with missing days, then checks coverage again after
the client finishes. Conflicting versions and old nested download layouts require
review; files are not flattened or versions chosen automatically. This needs
Python 3 with NumPy, netCDF4, and cftime in the download and processing environments.
Coverage validates timestamps, not scientific field quality.

Monthly preparation, time-series regridding, and vertical interpolation build
replacements in unique temporary workspaces beside their final files. They read
back the complete candidate with CDO and check variable names and timestamps;
vertical interpolation also checks configured target levels. A successful candidate
replaces the final file by a same-filesystem rename. Failed workers preserve the
previous final file, and their failure propagates to the job. Preparation therefore
needs working space on the output filesystem; `MIN_FREE_GB` checks that filesystem
in the temporal worker. The existing CDO defaults remain `/usr/bin/cdo` (temporal)
and `cdo` on PATH (vertical); `CDO` can select the executable explicitly.

An output-specific `.lock` directory rejects simultaneous writers. Downloaders
similarly lock each month. Normal exits and handled signals clean up owned locks
and workspaces. SIGKILL, node loss, or filesystem failures can leave them behind:
check the relevant jobs are no longer running before manually removing only the
stale lock/workspace. A lock is never automatically treated as stale. Protection
is per file, not a transaction across a complete run.

Missing vertical-axis descriptors are built privately for each invocation; existing
configured descriptors remain readable as before. `OVERWRITE_OUTPUTS=no` still
retains existing vertical outputs and explicitly reports that freshness was not
verified. Source/settings freshness checks remain separate work; protected exporter writes
are described below and do not certify existing products as current.

### Protected layer, depth, and delivery writes

The fine/pelagic layer tool, depth splitter, and CSV/Parquet/GeoTIFF exporters now
write replacements into unique temporary workspaces beside each destination. Each
output has an exclusive `.lock` directory. A writer never removes someone else's
lock, and only publishes its candidate after format-specific readback succeeds:

- NetCDF: read all fields and compare values, coordinates, attributes, and structure
  with the dataset prepared by the existing calculation. Unchanged 2D copies also
  use protected publication; the depth splitter verifies byte-for-byte copies.
- CSV/Parquet: reopen the table and compare columns, rows, and values with the
  prepared table (CSV uses a small floating-point round-trip tolerance).
- GeoTIFF: read all encoded pixels and check shape, dtype, nodata, transform, CRS,
  and variable/scale/offset metadata. CLI-only GDAL validation needs both
  `gdal_translate` and `gdalinfo` and temporary space for an ENVI readback.

Scientific calculations, table columns, raster encoding settings, filenames, and
final layouts are retained. Existing overwrite controls keep their meaning; the
CSV exporter and depth splitter still replace their outputs when run. These checks
add readback I/O and require space for the old file and its candidate. A failed
writer or validation leaves the previous final file intact and fails the job.
Protection is per output, not a transaction across all outputs from a source file.
Each generated delivery output also gets a sidecar fingerprint named
`<output>.provenance.json`. The sidecar records the source file path, source size,
source mtime, script identity, output path, and relevant export settings. When a
tool would keep an existing output because `OVERWRITE=no`, the sidecar must match
the current source/settings; missing or mismatched provenance fails the job and
preserves the existing output.

GeoTIFF runs sharing an output root also lock `geotiff_manifest.csv`. File workers
within a run remain parallel. Each run uses private manifest rows; worker failures
retain the previous manifest instead of being accepted merely because rows exist.
Completed TIFFs can remain after a later worker fails; the failed run must be
reviewed/rerun before treating its manifest as a complete account of those files.
Manifest publication uses an atomic rename on its destination filesystem.

GeoTIFF manifest rows now include `publication_status`: `validated_replacement`
for newly written/read-back TIFFs and `fresh_existing` for skipped TIFFs whose
sidecar provenance matches the current source and settings. Skipped TIFFs retain
previously recorded metadata where available; unknown fields stay blank rather
than being inferred from current settings.

### Planned adjustment sequence

The current cleanup and hardening work proceeds in this order:

1. Safe publication for preparation and delivery outputs.
   This is implemented for daily download coverage, monthly preparation,
   vertical interpolation, layer/depth NetCDF products, CSV, Parquet, and
   GeoTIFF exports.
2. Naming and role reconciliation.
   Before adding freshness/provenance records, reassess whether active path names,
   runner names, headers, and README descriptions match the current workflow. This
   includes the updated decision that CESM/RCP85 products are no longer part of
   the active or planned production pipeline.
3. Freshness/provenance checks.
   Delivery outputs now write lightweight fingerprints so existing outputs can be
   classified by whether they match the current sources, settings, and code,
   rather than only by whether a destination file exists.
4. Later cleanup or retirement.
   Only after the naming/role audit identifies exact callers and risks should any
   additional deprecation, archival move, or rename be proposed.

The naming pass is expected to classify each candidate as documentation-only,
safe/non-scientific cleanup, architectural/refactoring, potentially
output-affecting, or a scientific decision requiring review. It does not authorize
directory moves, script renames, or scientific configuration changes by itself.

Normal completion, Python exceptions, and handled termination clean owned output
locks and workspaces. After SIGKILL, node loss, or storage errors, inspect remaining
jobs before manually recovering stale `.lock` directories or hidden workspaces.
Never remove a lock while its writer could still be active.

### Operational order for a new model

1. Discover and download historical and scenario inputs using the existing ESGF
   tools. Keep the selected version/member/checksum manifest.
2. Set explicit `SMOKE_MODEL`, `SMOKE_SCENARIO`, `SMOKE_VARS`, and `SMOKE_WINDOWS`.
   Run `STEP=inputs` with `scripts/runners/ipcc_esgf/run_one_model_smoke_test.sh`
   for raw-input checks, or `STEP=preflight` to include baseline/root checks.
   These inspect actual months, historical/future member pairing, source-unit
   consistency, and the current `lev` in metres convention for 3D inputs.
3. Submit `RUN=yes STEP=monthly`, retain all job IDs, and wait for completion.
   Verify those IDs and run `STEP=audit` before vertical processing.
4. Submit `vertical`, `climatology`, `delta`, and `add` separately. Before each
   dependent submission, wait and update `PREVIOUS_JOB_IDS` to its actual
   prerequisites. For mixed selections, climatology needs monthly jobs for 2D
   fields and vertical jobs for 3D fields. `zooc` currently stops at delta.
5. Organize the accepted products; derive per-model current speed before its
   ensemble, then generate required depth/layer/pelagic and delivery products.
6. Validate the release and record its provenance as described below.

The helper defaults to `RUN=no` for submission commands. The runbook contains a
worked example; stages must not be submitted as an unattended consecutive block.
Passing preflight does not approve an unfamiliar model's scientific conventions.

### Release evidence for the data paper

Prepare an independently reviewed file list with one path relative to
`PRODUCT_ROOT` per line. Supply it as `EXPECTED_FILES` to
`scripts/tools/audit_ocean_downscaling_product_integrity.sh`, alongside `OUT_FILE`
for the report. A list made only from present files cannot identify absent products.
The list must match audit filters; excluded expected files are also reported.

Run the value, unit/depth, and delivery checks applicable to the release. Compare
representative decoded GeoTIFF/COG values, scaling, nodata, grids, and masks with
source NetCDF. Record actual effective settings in a JSON object, then run:

```bash
SETTINGS_FILE=/path/to/effective_settings.json \
OUT_FILE=/path/to/release_provenance.json \
bash scripts/tools/record_ocean_pipeline_release.sh \
  /path/to/source_manifest.csv \
  /path/to/reviewed_expected_products.txt \
  /path/to/release_integrity.csv \
  /path/to/selected_release_products
```

The output report must be new. Include the actual release inputs/reports/products;
directories are hashed recursively. Local synthetic regression checks support the
safeguards, but a representative physical and BGC run on the production cluster,
comparison with accepted outputs, and review of real release reports remain
required acceptance work. Scientific choices such as ensemble weighting, filling,
calendars, and bounds remain separate review decisions.

## Monthly coverage validation before climatology

Both climatology workers require exactly one actual timestep per requested month.
They read the NetCDF timestamps with `cdo showtimestamp` before merging inputs or
removing an existing climatology. Missing months and duplicate months stop the job
with an explicit diagnostic; duplicate diagnostics include source filenames.
Filename selection alone and `EXPECTED_N` are not proof of complete coverage.

The time-series worker checks only timestamps inside `WINDOW_START`/`WINDOW_END`
and follows the existing `MERGE_INPUTS` selection. The monthly-file worker checks
all timestamps in the selected files and rejects any outside the requested window,
because its existing calculation averages entire files. Gregorian, no-leap, and
360-day dates are counted as year/month pairs without changing their calendars.

For a coverage failure, correct the selected inputs (download missing months or
resolve overlapping chunks) and rerun that stage. The guard does not fill missing
months, choose between duplicate records, or change `timmean`, grids, or filling
settings. Passing coverage does not by itself validate field values or spatial grids.

Run the focused tests with Python 3, CDO, and `ncgen` available:

```bash
python3 scripts/tools/test_climatology_monthly_coverage.py
```

For the broader safeguards, also install `numpy`, `xarray`, `netCDF4`/`cftime`
and provide Rscript, then run:

```bash
python3 scripts/tools/test_pipeline_safeguards.py
```

## Code lifecycle

The [September 2026 code audit](../docs/code_lifecycle_audit_2026-09-12.md) records
script and function coverage, retirement decisions, and validation limits.
The [September 15 naming and role audit](../docs/pipeline_naming_role_audit_2026-09-15.md)
records the updated sequence before freshness/provenance: first reconcile active
names and roles, then add source/settings fingerprints, then consider later
cleanup or archival.
Superseded non-coastal addition, patch-style hindcast coastal filling, and the
local CESM download experiment are now under
[legacy/deprecated](../legacy/deprecated/README.md). Use the coastal-fill production
workers and the direct `0p25 -> 0p05_glorys_coast` baseline workflow for new runs.
The September audit retained CESM reproduction utilities because external usage
had not been disproved at that baseline. The current cleanup sequence now
reassesses that decision against the later project decision that CESM/RCP85 is no
longer part of the active or planned production pipeline. Until that naming/role
audit is completed, keep the files in place and treat any CESM-specific entrypoint
as historical/reproduction code, not a current production path. The original
unfilled `0p05` baseline, standalone audits, and delivery exporters remain
available.

## Repository Layout

Selected top-level entries and the current script inventory (no directory changes):

```text
cesmle-ocn-fetch/
├── data/                           # Lightweight manifests/layout; large data live externally
├── docs/                           # Runbooks, audit records, and reference material
├── legacy/deprecated/              # Archived workflows, including CESM/RCP85 reproduction
├── scripts/
│   ├── R/
│   │   ├── audit_pipeline_path_assumptions.R
│   │   ├── discover_ipcc_esgf_nci_cmip6.R
│   │   └── fetch_ipcc_esgf_cmip6_manifest.R
│   ├── bash/
│   │   ├── archive_sb5_legacy_storage_roots.sh
│   │   ├── assess_sb5_storage_migration.sh
│   │   ├── bgc_monthly_download.slurm.sh
│   │   ├── download_GLORYS_parallel.sh
│   │   ├── prepare_sb5_storage_layout.sh
│   │   └── process_esgf_wget_scripts.sh
│   ├── core/
│   │   ├── add_anomaly_to_baseline_with_coastal_fill.slurm.sh
│   │   ├── climatology_window_from_monthly_files.slurm.sh
│   │   ├── climatology_window_from_timeseries.slurm.sh
│   │   ├── delta_from_climatologies.slurm.sh
│   │   ├── temporal_aggregate_regrid.slurm.sh
│   │   └── vertical_interpolate_to_reference.slurm.sh
│   ├── lib/
│   │   └── ipcc_esgf_discovery.sh
│   ├── runners/
│   │   ├── downscaling/
│   │   │   └── run_add_anomaly_to_trusted_baseline_with_coastal_fill.sh
│   │   ├── global_ocean_biogeochemistry_hindcast/
│   │   │   ├── run_climatology_window.sh
│   │   │   ├── run_temporal_aggregate_regrid.sh
│   │   │   └── run_vertical_interpolate_to_reference.sh
│   │   ├── glorys/
│   │   │   ├── run_climatology_window.sh
│   │   │   └── run_temporal_aggregate_regrid.sh
│   │   ├── ipcc_esgf/
│   │   │   ├── run_climatology_window.sh
│   │   │   ├── run_delta_from_climatologies.sh
│   │   │   ├── run_fetch_cmip6_manifest.slurm.sh
│   │   │   ├── run_one_model_smoke_test.sh
│   │   │   ├── run_temporal_aggregate_regrid.sh
│   │   │   └── run_vertical_interpolate_to_reference.sh
│   │   ├── ipcc_esgf_to_hindcast/
│   │   │   └── run_add_anomaly_to_baseline_with_coastal_fill.sh
│   │   └── products/
│   │       ├── run_aggregate_ocean_downscaling_products_fine_layers.sh
│   │       ├── run_aggregate_ocean_downscaling_products_pelagic_layers.sh
│   │       ├── run_audit_ocean_downscaling_product_integrity.sh
│   │       ├── run_audit_ocean_downscaling_product_values.sh
│   │       ├── run_build_ocean_downscaling_ensemble_products.sh
│   │       ├── run_create_cog_sample_products.sh
│   │       ├── run_derive_current_speed_products.sh
│   │       ├── run_export_ocean_downscaling_products_bydepth_to_csv.sh
│   │       ├── run_export_ocean_downscaling_products_depths_to_parquet.sh
│   │       ├── run_export_ocean_downscaling_products_layers_to_geotiff.sh
│   │       ├── run_export_ocean_downscaling_products_layers_to_parquet.sh
│   │       ├── run_export_ocean_downscaling_products_pelagic_to_geotiff.sh
│   │       ├── run_export_ocean_downscaling_products_pelagic_to_parquet.sh
│   │       ├── run_organize_ocean_downscaling_products.sh
│   │       ├── run_remap_hindcast_baseline_to_0p05.sh
│   │       ├── run_remap_hindcast_baseline_to_0p05_glorys_coast.sh
│   │       ├── run_split_ocean_downscaling_products_by_depth.sh
│   │       └── run_stage_ocean_downscaling_sample_products.sh
│   └── tools/
│       ├── aggregate_ocean_downscaling_products_by_depth_bins.sh
│       ├── audit_downscaled_products.sh
│       ├── audit_ocean_downscaling_product_integrity.sh
│       ├── audit_ocean_downscaling_product_values.sh
│       ├── audit_units_and_depths.sh
│       ├── build_ocean_downscaling_ensemble_products.sh
│       ├── create_cog_sample_products.sh
│       ├── derive_current_speed_products.sh
│       ├── export_ocean_downscaling_products_bydepth_to_csv.sh
│       ├── export_ocean_downscaling_products_to_geotiff.sh
│       ├── export_ocean_downscaling_products_to_parquet.sh
│       ├── organize_ocean_downscaling_products.sh
│       ├── record_ocean_pipeline_release.sh
│       ├── remap_hindcast_baseline_to_0p05.sh
│       ├── remap_hindcast_baseline_to_0p05_glorys_coast.sh
│       ├── split_ocean_downscaling_products_by_depth.sh
│       ├── stage_ocean_downscaling_sample_products.sh
│       ├── test_climatology_monthly_coverage.py
│       └── test_pipeline_safeguards.py
└── README.md
```

## Repository Philosophy

This is a cluster-oriented workflow repository.

That means:

- the code assumes Slurm;
- large data are expected on HPC/shared filesystems, not in git;
- local checkout is mainly for editing scripts and docs;
- many paths are cluster-specific;
- empty local data directories are expected and normal.

## Architecture And Script Roles

The newer structure is organized around **what kind of operation is being
performed**.

### `scripts/core/`

Reusable worker scripts. These do the actual processing.

- [temporal_aggregate_regrid.slurm.sh](../scripts/core/temporal_aggregate_regrid.slurm.sh)
  - generic monthly preparation and horizontal harmonization
  - supports two input layouts:
    - `year_month`
    - `timeseries`
  - supports:
    - daily input that must be aggregated to monthly
    - already-monthly input that skips aggregation
    - direct regridding/harmonization to a target grid

- [vertical_interpolate_to_reference.slurm.sh](../scripts/core/vertical_interpolate_to_reference.slurm.sh)
  - generic vertical interpolation to a reference vertical grid
  - can reuse or create shared z-axis descriptors
  - supports source-unit conversion such as `cm -> m`
  - writes vertically matched outputs such as `on_glorys/`

- [climatology_window_from_monthly_files.slurm.sh](../scripts/core/climatology_window_from_monthly_files.slurm.sh)
  - computes a climatology from many monthly files
  - intended for layouts like one file per month in a `parts/` directory
  - can dynamically fill missing top climatology layers from the first deeper
    valid layer in each water column

- [climatology_window_from_timeseries.slurm.sh](../scripts/core/climatology_window_from_timeseries.slurm.sh)
  - computes a climatology from one long time-series file or a few chunked
    time-series files
  - merges chunks when needed before selecting the target window

- [delta_from_climatologies.slurm.sh](../scripts/core/delta_from_climatologies.slurm.sh)
  - computes `future climatology - baseline climatology`
  - can optionally regrid the resulting delta to a target grid
  - keeps the subtraction logic generic while runners decide when regridding
    is part of the dataset workflow

- [add_anomaly_to_baseline_with_coastal_fill.slurm.sh](../scripts/core/add_anomaly_to_baseline_with_coastal_fill.slurm.sh)
  - current production final addition/downscaling worker
  - reads one trusted baseline climatology and one anomaly/delta file
  - can remap the anomaly onto the trusted target grid before addition
  - can repair missing anomaly cells only inside the trusted target wet mask or
    an external coastal mask such as the GLORYS `thetao` wet mask
  - can optionally fill missing baseline cells inside an external coastal mask
    before addition, but the current IPCC/ESGF biogeochemistry path now reads
    an already-filled GLORYS-coast hindcast baseline and leaves this option off
  - currently supports `nearest` and `distance_weighted` anomaly fill methods
  - the current distance-weighted implementation reuses precomputed local
    donor geometry instead of rebuilding the donor search from scratch for
    every missing coastal cell
  - donor values come only from the original finite field being repaired, so
    newly filled coastal cells do not become donors during the same fill pass
  - can optionally require complete anomaly coverage inside the wet mask after
    the bounded donor search; this second pass lets repaired anomaly cells
    propagate locally to fill any remaining wet-mask gaps
  - when complete coverage is required, any anomaly cells still missing after
    local propagation can receive an explicit fallback anomaly value; the
    current IPCC/ESGF biogeochemistry default is `0`, meaning baseline
    unchanged where no anomaly donor exists
  - adds the repaired anomaly to the baseline
  - then dynamically fills missing top layers in the final output
  - writes the native output and can optionally regrid a final delivery copy

- [add_cesm_members_to_glorys_with_coastal_fill.slurm.sh](../legacy/deprecated/scripts/core/add_cesm_members_to_glorys_with_coastal_fill.slurm.sh)
  - archived historical/reproduction CESM to GLORYS orchestration worker for the
    coastal-fill branch
  - submits one Slurm job per physical variable while processing many CESM
    member anomaly files inside that job
  - delegates the actual per-file anomaly-addition work to
    [add_anomaly_to_baseline_with_coastal_fill.slurm.sh](../scripts/core/add_anomaly_to_baseline_with_coastal_fill.slurm.sh)

### `scripts/runners/`

Dataset-specific submitters. These define:

- variables
- scenarios
- windows
- input/output paths
- dataset-specific assumptions

and then call the generic workers in `scripts/core/` using `sbatch`.

### `scripts/tools/`

Utility workflows that are still cluster-oriented, but are better understood as
packaging/export/organization steps than as reusable scientific operators.

- [organize_ocean_downscaling_products.sh](../scripts/tools/organize_ocean_downscaling_products.sh)
  - builds a curated copy-only product tree under:
    `/home/SB5/ocean_downscaling_products`
  - organizes products into:
    - `baseline/`
    - `future/`
  - supports resolution-aware curated baseline products where available
  - reads the current final downscaled layout:
    `/home/SB5/downscaled/<model>/<realization>/<scenario>/<var>/...`
  - writes future products with that provenance preserved:
    `future/<model>/<realization>/<scenario>/<var>/<window>/<resolution>/`
  - copies only expected future resolutions by variable:
    GLORYS-target variables (`thetao`, `so`, `uo`, `vo`, `zos`, `mlotst`,
    and `siconc`) use `0p05` only; hindcast-target variables (`chl`, `o2`,
    and `ph`) use both `0p05` and `0p25`
  - future-product organization can be restricted to one model with
    `MODEL=<model>` or to an explicit space-separated list with
    `MODELS="<model1> <model2> ..."`; when `MODELS` is set it takes
    precedence over any stale `MODEL` value. Use `MODELS` instead of
    `MODEL=auto` when refreshing only selected CMIP6 products while leaving
    CESM/legacy products untouched
  - the Slurm runner accepts `EXCLUDE_NODES="<node1>[,<node2>...]"` for
    avoiding nodes with missing mounts or permissions during copy jobs
  - still supports older CESM-style window-folder layouts as a transition
    fallback

- [remap_hindcast_baseline_to_0p05.sh](../scripts/tools/remap_hindcast_baseline_to_0p05.sh)
  - reads hindcast baseline climatologies from:
    `/home/SB5/reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p25`
  - writes derived hindcast baseline climatologies to:
    `/home/SB5/reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p05`
  - auto-detects variable directories by requiring a `clim_windows/`
    subdirectory under the hindcast root
  - remaps with `cdo`
  - uses the same grid-type-based method resolution pattern used elsewhere in
    the repository:
    - `remapbil` for regular lon/lat sources
    - `remapdis` for curvilinear or unstructured sources
  - parallelizes at the file level by default

- [remap_hindcast_baseline_to_0p05_glorys_coast.sh](../scripts/tools/remap_hindcast_baseline_to_0p05_glorys_coast.sh)
  - supports explicit `CLIMATOLOGY_MODE=monthly` to prepare twelve
    `2006-2014` BGC baselines per variable before monthly downscaling
  - monthly mode requires `BASELINE_SCRATCH_ROOT`; the existing runner submits
    one job per variable, processes one month at a time, and checks all requested
    input/matching GLORYS `thetao` monthly mask filenames before submission
  - uses the existing remapping and coastal-fill policies, restores/verifies the
    exact source climatology time/bounds after remapping and filling, and writes
    `monthly_0p05_glorys_coast/<var>/clim_monthly/` products with the existing
    `_grid_0p05_global.nc` suffix
  - computes in private scratch workspaces and publishes completed files through
    temporary SB5 files; output locks prevent competing writers, failed copies
    preserve accepted outputs, and handled failures clean private workspaces
  - `OVERWRITE=no` retains existing outputs; retained outputs still require the
    same independent validation as newly generated files
  - current preferred biogeochemistry baseline derivation for downscaling
  - reads hindcast baseline climatologies from:
    `/home/SB5/reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p25`
  - remaps each variable to the GLORYS `0.05` grid
  - fills missing coastal cells inside the GLORYS wet mask, currently taken
    from the GLORYS `thetao` `2006-2014` climatology
  - writes a complete all-variable root:
    `/home/SB5/reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p05_glorys_coast`
  - keeps the same `<var>/clim_windows/` tree and
    `_grid_0p05_global.nc` filename suffix
  - uses only originally finite cells as donors during coastal interpolation;
    newly filled cells do not become donors during the same pass
  - rewrites outputs as NetCDF4 with zlib compression, so old/new file sizes
    are not a reliable coverage check; compare valid/missing cell counts
    instead

- [split_ocean_downscaling_products_by_depth.sh](../scripts/tools/split_ocean_downscaling_products_by_depth.sh)
  - reads curated 3D products from:
    `/home/SB5/ocean_downscaling_products`
  - mirrors them into one of:
    `/home/SB5/ocean_downscaling_products_bydepth`
    `/home/SB5/ocean_downscaling_products_depths`
  - writes one NetCDF file per depth layer
  - supports `MAX_DEPTH_M` to limit exported depth centers, for example
    `MAX_DEPTH_M=600`
  - parallelizes at the file level using the allocated Slurm CPUs
  - includes a zero-padded depth token in filenames such as:
    `depth_0005p079m`
  - depth tokens use `MIN_DECIMALS=3` by default; if two source depths round to
    the same token, the splitter stops with an error instead of overwriting
    output files
  - the runner can also submit a dependent GeoTIFF export job with
    `GEOTIFF=yes`, reusing
    [export_ocean_downscaling_products_to_geotiff.sh](../scripts/tools/export_ocean_downscaling_products_to_geotiff.sh)

- [aggregate_ocean_downscaling_products_by_depth_bins.sh](../scripts/tools/aggregate_ocean_downscaling_products_by_depth_bins.sh)
  - reads curated 3D products from:
    `/home/SB5/ocean_downscaling_products`
  - writes aggregated layer products into one of:
    `/home/SB5/ocean_downscaling_products_layers`
    `/home/SB5/ocean_downscaling_products_pelagic`
  - is designed to run on subtree-specific inputs such as `baseline/<var>` or
    `future/<model>/<realization>/<scenario>/<var>`, while still
    parallelizing across files inside that subtree
  - supports two bin sets:
    - fine depth intervals such as `0-25 m`, `25-50 m`, `50-100 m`
    - broad pelagic zones such as `epipelagic`, `mesopelagic`,
      `bathypelagic`, `abyssopelagic`
  - computes thickness-weighted vertical means using explicit vertical bounds
    when present, or reconstructed bounds from depth centers when bounds are
    absent
  - writes one NetCDF file per configured depth bin
  - this is the current active derived-product workflow for vertical layer
    products

- [export_ocean_downscaling_products_bydepth_to_csv.sh](../scripts/tools/export_ocean_downscaling_products_bydepth_to_csv.sh)
  - reads by-depth NetCDF files from:
    `/home/SB5/ocean_downscaling_products_bydepth`
  - mirrors them into:
    `/home/SB5/ocean_downscaling_products_bydepth_txt`
  - parallelizes at the file level using the allocated Slurm CPUs
  - exports CSV columns as:
    `x,y,depth,<variable>_<units>`
  - this remains available for exporting individual-depth slices, but it is not
    part of the current active derived-product workflow

- [export_ocean_downscaling_products_to_geotiff.sh](../scripts/tools/export_ocean_downscaling_products_to_geotiff.sh)
  - reads 2D NetCDF products from trees such as:
    `/home/SB5/ocean_downscaling_products_layers`
    `/home/SB5/ocean_downscaling_products_pelagic`
    `/home/SB5/ocean_downscaling_products_depths`
  - mirrors them into compressed GeoTIFF trees such as:
    `/home/SB5/ocean_downscaling_products_layers_geotiff`
    `/home/SB5/ocean_downscaling_products_pelagic_geotiff`
    `/home/SB5/ocean_downscaling_products_depths_geotiff`
  - encodes floating-point values as integers:
    `stored_value = round(real_value * scale_factor)`
  - stores the corresponding decode rule as:
    `real_value = stored_value / scale_factor`
  - uses variable-aware scale defaults and automatically promotes from
    `Int16` to `Int32` when encoded values do not fit safely in `Int16`
  - writes `geotiff_manifest.csv` with scale factors, data types, nodata
    values, units, and source/output paths for downstream Shiny/terra use
  - this is a complementary final delivery export beside the current Parquet
    products

### `legacy/scripts/slurm/`

Archived pre-refactor workflow scripts kept for provenance and reference.
These are not the active workflow surface anymore, but they remain tracked so
the original production implementations are still documented in the repository.

## Common Processing Stages

The current logic is easiest to understand in three immediate processing layers,
followed by the later downscaling stages.

### 1. Monthly Preparation / Grid Harmonization

This stage creates or prepares monthly files on a common horizontal grid.

Use:

- [temporal_aggregate_regrid.slurm.sh](../scripts/core/temporal_aggregate_regrid.slurm.sh)

This stage is the generalized version of what older scripts such as
[glorys_monthly_0p05.slurm.sh](../legacy/scripts/slurm/glorys_monthly_0p05.slurm.sh)
were doing.

Typical outputs live in `parts/`.

Examples:

- Hindcast monthly outputs:
  `/home/SB5/reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p25/<var>/parts/*.nc`
- IPCC/ESGF regridded monthly time-series:
  `/home/SB5/ipcc_esgf/monthly_1deg/<model>/<member>/<scenario>/<var>/parts/*.nc`

Important note:

- the temporal regrid worker can run with `METHOD=auto`
- in auto mode it reads the source `gridtype` from the file metadata
- curvilinear or unstructured grids use `remapdis`
- regular lon/lat grids use `remapbil`
- this matters for some native-grid ocean products where bilinear remapping
  introduces seam artifacts that then propagate into later steps

### 2. Vertical Interpolation To GLORYS Levels

This stage takes horizontally harmonized files and interpolates them onto the
GLORYS vertical grid.

Use:

- [vertical_interpolate_to_reference.slurm.sh](../scripts/core/vertical_interpolate_to_reference.slurm.sh)

Typical outputs live in `on_glorys/`.

Examples:

- Hindcast:
  `/home/SB5/reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p25/<var>/on_glorys/*.nc`
- IPCC/ESGF 3D variables:
  `/home/SB5/ipcc_esgf/monthly_1deg/<model>/<member>/<scenario>/<var>/on_glorys/*.nc`

2D IPCC/ESGF variables such as `zos`, `mlotst`, and `siconc` skip this stage
and use the horizontally harmonized `parts/` files directly for climatology
windows.

This stage is the generalized version of the old CESM vertical-matching idea
implemented in
[cesm_vertical_regrid.slurm.sh](../legacy/scripts/slurm/cesm_vertical_regrid.slurm.sh).

### 3. Climatology Windows

This stage produces one mean over a requested time window from monthly data.

There are two cases.

#### Many monthly files

Use:

- [climatology_window_from_monthly_files.slurm.sh](../scripts/core/climatology_window_from_monthly_files.slurm.sh)

This is the GLORYS-style or hindcast-style case:

- one file per month
- many files in `parts/`
- then merge and compute `timmean`

#### Long monthly time-series files

Use:

- [climatology_window_from_timeseries.slurm.sh](../scripts/core/climatology_window_from_timeseries.slurm.sh)

This is the CESM-style or IPCC/ESGF-style case:

- one long monthly time-series file
- or a few chunked monthly time-series files
- merge chunks if needed
- select the date window
- compute `timmean`

### 4. Later Downscaling Stages

The newer generalized scripts now cover the preparation and climatology parts of
the workflow, but the repository still includes the later downscaling logic that
follows after climatologies are available.

Those later stages include:

- model-specific climatological change fields
- remapping of change-field products where needed
- addition of change fields to a baseline field
- final downscaled output generation

In the newer generalized structure, those later-stage operations are now
represented by:

- [delta_from_climatologies.slurm.sh](../scripts/core/delta_from_climatologies.slurm.sh)
- [add_anomaly_to_baseline_with_coastal_fill.slurm.sh](../scripts/core/add_anomaly_to_baseline_with_coastal_fill.slurm.sh)

The original CESM-to-GLORYS scripts for these later stages are still kept for
historical reference in [legacy/scripts/slurm](../legacy/scripts/slurm),
including:

- [cesm_member_deltas_0p05.slurm.sh](../legacy/scripts/slurm/cesm_member_deltas_0p05.slurm.sh)
- [cesm_add_to_glorys_downscale.slurm.sh](../legacy/scripts/slurm/cesm_add_to_glorys_downscale.slurm.sh)

So the generalized `core/` plus `runners/` structure should be read as the
full pipeline structure, with the newer generalized code increasingly covering
the later anomaly/delta/downscaling steps as well.

## Current Workflow Families

### GLORYS

Typical older logic:

1. monthly means at `0.05°`
2. baseline climatology from monthly files

Closest modern abstraction:

- monthly prep/harmonization:
  [temporal_aggregate_regrid.slurm.sh](../scripts/core/temporal_aggregate_regrid.slurm.sh)
- climatology from monthly files:
  [climatology_window_from_monthly_files.slurm.sh](../scripts/core/climatology_window_from_monthly_files.slurm.sh)

Modern GLORYS runners now live in:

- [run_temporal_aggregate_regrid.sh](../scripts/runners/glorys/run_temporal_aggregate_regrid.sh)
- [run_climatology_window.sh](../scripts/runners/glorys/run_climatology_window.sh)

Current GLORYS logic in the new runner architecture:

1. aggregate daily GLORYS files to monthly means and harmonize them to `0.05°`
2. compute one `2006-2014` baseline climatology per variable from the monthly
   files

GLORYS preparation defaults to `OUTPUT_CHUNK_TYPE=auto`: the final remap uses
the installed CDO's `-f nc4c -k auto` options. This changes storage layout, not
the remapping method, precision, missing-value rule, grid, or dates. The generic
worker and other dataset runners retain the previous policy unless explicitly
given this option; `OUTPUT_CHUNK_TYPE=inherit` restores it for GLORYS as well.

This choice is important with CDO 2.4.0: its `-k grid` implementation falls back
to one-latitude-row chunks above 16,777,216 horizontal cells. The 7200 x 3601
GLORYS grid exceeds that limit. `-k auto` instead groups 36 latitude rows at
that resolution (approximately 1 MB per float32 chunk), reducing chunk
management and small-read overhead. This is a storage optimization, not a
guarantee of throughput on a shared filesystem. The implementation is documented
in the [official CDO 2.4.0 source](https://code.mpimet.mpg.de/attachments/29313),
`libcdi/src/cdf_write.c`.

For monthly climatology production, the existing monthly-file worker can stage
the required inputs and calculate on scratch without repacking or modifying
prepared inputs. GRIT documents `/home/hpc-scratch` as its NVMe scratch resource,
open to users but not backed up; unused files can be removed after three months.
See [GRIT scratch storage](https://bookstack.grit.ucsb.edu/books/hpc-usage/page/scratch-space).

```bash
CLIMATOLOGY_MODE=monthly \
CLIM_SCRATCH_ROOT="/home/hpc-scratch/${USER}/cesmle-ocn-fetch" \
CLIM_WORKERS=1 \
VARS="so" \
bash scripts/runners/glorys/run_climatology_window.sh
```

The default `CLIM_SCRATCH_POLICY=per_month` staging is opt-in and supports
**monthly mode only**, with one field
worker per job. Whole-window and seasonal processing retain their existing
behavior; passing a scratch root for those modes fails before calculation.
The worker creates a unique scratch directory containing the variable and
Slurm job ID. Each month stages only its contributing input files using plain
file copies, then runs the existing CDO mean and metadata/top-fill finalizer
entirely on scratch. Before each month it checks free space against the input
bytes, two uncompressed field sizes, and a reserve of
`CLIM_SCRATCH_HEADROOM_GB=10`. This does not reserve shared storage space.
New fields calculated on scratch use `-k auto` for their output layout; no
conversion pass over the permanent inputs is performed.

The completed field is copied into a private sibling workspace on the output
filesystem. Byte count, dimensions, coordinate values, and serialized time
metadata are checked before replacing its shared temporary field. All 12 fields
must succeed before final monthly publication. Permanent input and output paths
remain on `/home/SB5`. The logs separate `[COPY IN]`, `[COPIED]`, `[CALCULATE]`,
`[COPY OUT]`, `[RETURNED]`, and `[READY]` with UTC timestamps, so elapsed time
includes staging and publication rather than just the CDO calculation.

Each finished month removes its scratch files. Normal job exit, handled failures,
and normal cancellation remove only that job's workspace, leaving the configured
scratch parent and other jobs' files alone. A node failure or uncatchable kill
can leave a workspace or output lock; identify it by the job ID, confirm no writer
remains, and remove only that abandoned workspace/lock. Do not clear shared
scratch directories. A lock prevents duplicate monthly writers for the same
variable and window.

#### Retained scratch inputs for monthly and seasonal production

`CLIM_SCRATCH_POLICY=shared` is a separate, opt-in policy supported by both
climatology workers and the GLORYS, hindcast, and IPCC/ESGF runners. Existing
jobs and the default `per_month` policy keep their established behavior.
No software is installed; shared mode requires the existing `rsync`, Python
NumPy/netCDF4 dependencies, and CDO.

For each January-December year window, shared mode verifies the union of monthly
and seasonal source coverage before transferring: the preceding December through
the final December, exactly one observation per month. Consequently a monthly
job in shared mode also requires the DJF boundary input. Time-series mode copies
whole contributing source chunks; it does not extract or copy only their
selected timesteps. An unusually long source chunk can therefore have a large
initial staging cost. Unrelated chunks are excluded.

```bash
# Example settings for a subsequent GLORYS monthly submission, not a command
# to replace an active recovery job. Run the seasonal submission afterward,
# with the same root and input paths, to reuse the staged inputs.
CLIM_SCRATCH_POLICY=shared \
CLIM_SCRATCH_ROOT="/home/hpc-scratch/${USER}/cesmle-ocn-fetch" \
CLIMATOLOGY_MODE=monthly CLIM_WORKERS=1 VARS=so \
bash scripts/runners/glorys/run_climatology_window.sh
```

The worker prints its exact `[SHARED CACHE]` directory. Accepted copies are
recorded using canonical source path, size and modification time, plus the
staged file's size and modification time. A subsequent job reports `[CACHE HIT]`
and avoids copying files whose provenance still matches. Changed sources or
changed staged files are transferred again. This detects ordinary changes, not
silent corruption that preserves those attributes; it is not a full scientific
array checksum. The cache is shared across windows using the same input location
and variable, with a private input view exposing only contributing files.

Transfers use one installed rsync process at a time, without `-z` or other
compression. Partial data is retained using `--partial-dir`; `--no-whole-file`
allows rsync to use it on retry. A resumed mounted-path transfer may still read
the full source over NFS to calculate differences. Do not assume this makes the
first transfer faster or eliminates source reads during partial recovery. The
main savings come from avoiding transfers of already accepted files.

Both monthly and seasonal calculations, including the time-series seasonal
selected window and weighted season-year intermediates, run in a private scratch
workspace with one field worker. Existing averaging, source-calendar weighting,
missing-value handling, metadata and top-fill methods remain in use. Outputs
are returned to a private publication directory on SB5, checked for size,
dimensions, coordinates and time metadata, and only then replace final files.
Publication is atomic per file, not a transaction across the whole family.
`[PUBLISHED]` identifies canonical products; the nested worker also logs its
scratch outputs while calculating.

Space checks include uncached source bytes, conservative uncompressed working
fields, the time-series selected window where applicable, and
`CLIM_SCRATCH_HEADROOM_GB` (default 10). They do not reserve space against other
jobs. Accepted inputs and resumable partials remain after success or failure;
normal exit/handled cancellation cleans the private calculation/publication
workspace and releases locks. Node failure can leave private workspaces and
stale locks. A lock rejects competing users of the same cache, so run monthly
and seasonal jobs sharing it sequentially. Confirm the writer stopped before
removing a stale lock; never remove a live job's files.

For future IPCC/ESGF production, the runner submits every requested window and
variable in one invocation. With the shared policy, windows for each individual
model/member/scenario/variable are linked by Slurm `afterok` dependencies.
Different variables have independent chains and can run in parallel. Selecting
only later windows starts a fresh chain at the first selected window. A failed
predecessor leaves its dependent jobs pending rather than starting competing or
failed-cache calculations; inspect and recover that chain before resubmitting.
The default policy retains independent window submission without dependencies.

After all products that need the cache have completed and passed validation,
remove only its exact printed cache directory, after confirming no active job
uses it. Retention is explicit: completing one family does not automatically
delete inputs still needed by another family or future window. Canonical data
remain on SB5; GRIT scratch is temporary, unbacked-up storage. Shared mode does
not consume the legacy `CLIM_REUSE_MONTHS` setting, and refuses it when nonempty.

Known finalized monthly temporary fields can be explicitly reused with
`CLIM_REUSE_MONTHS="01"` (space-separated two-digit months). Only request this
for fields previously completed with the same scientific settings. The worker
checks product type, month, contributing count, source shape/coordinates/units,
time bounds, and that no contributing source file is newer than the field. It
does not infer completion from file size or automatically reuse unknown partial
outputs, and these checks do not reconstruct missing provenance for old fields.
A requested field that fails validation stops the run without overwriting it.
Do not apply a salinity-specific reuse list to other variables indiscriminately.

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

The sibling workspace keeps incomplete copies out of the monthly input glob.
The original stays in place if copying or validation fails; a same-filesystem
rename publishes a successful replacement. Repacking requires a full read and
write once. It does not require re-downloading, regridding, new software, or new
scripts. Restrict the operation to affected prepared inputs; raw downloads and
accepted climatologies are not part of this conversion.

Important notes:

- the modern GLORYS runner family is intentionally minimal because this branch
  is a baseline-only workflow in the current repository
- it now follows the same lightweight-runner plus generic-core structure as the
  other dataset families

### CESM (retained reproduction workflow)

CESM/RCP85 is excluded from the current CMIP6 ensemble and sample defaults.
These preprocessing and coastal-fill runners remain available for reproduction.
The superseded non-coastal runner is archived under `legacy/deprecated/`.

Typical older logic:

1. horizontal regrid
2. vertical interpolation to GLORYS levels
3. climatology windows from member time-series files
4. deltas between future and baseline climatologies
5. addition of deltas to the GLORYS baseline

Closest modern abstraction:

- horizontal regrid:
  [temporal_aggregate_regrid.slurm.sh](../scripts/core/temporal_aggregate_regrid.slurm.sh)
- vertical interpolation:
  [vertical_interpolate_to_reference.slurm.sh](../scripts/core/vertical_interpolate_to_reference.slurm.sh)
- climatology from time-series files:
  [climatology_window_from_timeseries.slurm.sh](../scripts/core/climatology_window_from_timeseries.slurm.sh)
- delta from climatologies:
  [delta_from_climatologies.slurm.sh](../scripts/core/delta_from_climatologies.slurm.sh)
- historical non-coastal baseline plus anomaly (deprecated):
  [add_anomaly_to_baseline.slurm.sh](../legacy/deprecated/scripts/core/add_anomaly_to_baseline.slurm.sh)
- baseline plus anomaly with coastal fill on a target wet mask, currently the
  GLORYS wet mask for IPCC/ESGF biogeochemistry:
  [add_anomaly_to_baseline_with_coastal_fill.slurm.sh](../scripts/core/add_anomaly_to_baseline_with_coastal_fill.slurm.sh)

Archived CESM reproduction runners now live in:

- [run_temporal_aggregate_regrid.sh](../legacy/deprecated/scripts/runners/cesm_to_glorys/run_temporal_aggregate_regrid.sh)
- [run_vertical_interpolate_to_reference.sh](../legacy/deprecated/scripts/runners/cesm_to_glorys/run_vertical_interpolate_to_reference.sh)
- [run_climatology_window.sh](../legacy/deprecated/scripts/runners/cesm_to_glorys/run_climatology_window.sh)
- [run_delta_from_climatologies.sh](../legacy/deprecated/scripts/runners/cesm_to_glorys/run_delta_from_climatologies.sh)
- [run_add_anomaly_to_baseline_with_coastal_fill.sh](../legacy/deprecated/scripts/runners/cesm_to_glorys/run_add_anomaly_to_baseline_with_coastal_fill.sh)

Historical CESM logic retained in the archived runner architecture:

1. regrid CESM monthly POP time-series to `1 degree`
2. vertically interpolate them to GLORYS depth levels
3. compute member-specific climatology windows from the regridded and
   vertically matched time series
4. compute member-specific CESM change fields from future and `2006-2014`
   climatologies
5. add those CESM change fields to the GLORYS baseline for the mapped variables

Important notes:

- the archived CESM runner family is centered on the `rcp85` branch,
  matching the old downstream CESM workflow organization
- the add-to-baseline stage currently preserves the old variable mapping:
  - `TEMP -> thetao`
  - `SALT -> so`
  - `UVEL -> uo`
- retained CESM downscaled products use the same provenance order as the
  IPCC/ESGF branch:
  `/home/SB5/downscaled/cesm_f09_g16/<member>/rcp85/<var>/0p05/<window>/`
  where `<member>` is derived from the CESM filename, for example `001`
- the newer CESM climatology, delta, and addition runners now build explicit
  expected member filenames rather than relying on wildcard first-match logic

### Global Ocean Biogeochemistry Hindcast

Current logic:

1. monthly inputs already organized by `YEAR/MONTH`
2. prepare/harmonize monthly outputs at `0.25 x 0.25`
3. vertically interpolate to GLORYS levels
4. later compute climatology windows

Relevant runners:

- [run_temporal_aggregate_regrid.sh](../scripts/runners/global_ocean_biogeochemistry_hindcast/run_temporal_aggregate_regrid.sh)
- [run_vertical_interpolate_to_reference.sh](../scripts/runners/global_ocean_biogeochemistry_hindcast/run_vertical_interpolate_to_reference.sh)
- [run_climatology_window.sh](../scripts/runners/global_ocean_biogeochemistry_hindcast/run_climatology_window.sh)

Important note:

- `spco2` is a surface field and is not appropriate for the vertical
  interpolation step.

### IPCC / ESGF

Current logic:

1. discover ESGF/IPCC files and write reviewable manifests
2. fetch/download selected first-member files
3. discover model, scenario, member, variable, table, and grid from CMIP-style
   filenames
4. regrid monthly time-series on native `gn` grids to `1 x 1`
5. vertically interpolate only 3D variables to GLORYS levels
6. compute climatology windows from vertically matched 3D products or from
   horizontally harmonized 2D products
7. compute IPCC/ESGF change fields from future and historical
   climatologies
8. regrid those change fields by trusted-baseline family:
   - GLORYS-target variables to `0.05 x 0.05`
   - hindcast-target variables to `0.25 x 0.25`
   - variables without a trusted baseline stay at `/delta_windows/`

Expected input organization:

```text
/home/SB5/ipcc_esgf/downloads/
└── <model>/
    └── <member>/
        └── <scenario>/
            └── <var>/
                └── *.nc
```

Regridded monthly products are organized as:

```text
/home/SB5/ipcc_esgf/monthly_1deg/
└── <model>/
    └── <member>/
        ├── historical/
        │   └── <var>/
        │       ├── parts/
        │       ├── on_glorys/        # 3D variables only
        │       ├── clim_windows/
        │       ├── tmp_clim/
        │       └── tmp_vinterp/      # 3D variables only
        └── <ssp-scenario>/
            └── <var>/
                ├── parts/
                ├── on_glorys/        # 3D variables only
                ├── clim_windows/
                ├── delta_windows/
                ├── delta_windows_0p05/   # GLORYS-target variables only
                ├── delta_windows_0p25/   # hindcast-target variables only
                ├── tmp_clim/
                ├── tmp_delta/
                └── tmp_vinterp/      # 3D variables only
```

Example:

```text
/home/SB5/ipcc_esgf/monthly_1deg/CNRM-ESM2-1/r1i1p1f2/ssp585/chl/delta_windows_0p25/
/home/SB5/ipcc_esgf/monthly_1deg/CNRM-ESM2-1/r1i1p1f2/ssp585/thetao/delta_windows_0p05/
```

The helper [ipcc_esgf_discovery.sh](../scripts/lib/ipcc_esgf_discovery.sh)
is sourced internally by the runners. It parses names such as:

```text
chl_Omon_CNRM-ESM2-1_ssp585_r1i1p1f2_gn_201501-210012.nc
```

and carries `model`, `scenario`, and `member` into later filenames. The default
member behavior is `MEMBER=auto`: one member is used automatically, zero members
are skipped with a warning, and multiple members stop the run until
`MEMBER=<member>` is set explicitly.

Before downloading large NetCDF files, use
[discover_ipcc_esgf_nci_cmip6.R](../scripts/R/discover_ipcc_esgf_nci_cmip6.R)
to query the ESGF NCI search API and write reviewable manifests:

```bash
Rscript scripts/R/discover_ipcc_esgf_nci_cmip6.R
```

The current CMIP6/IPCC search target is:

- models:
  `CNRM-ESM2-1`, `IPSL-CM6A-LR`, `MPI-ESM1-2-HR`, `MPI-ESM1-2-LR`,
  and `UKESM1-0-LL`
- experiments:
  `historical`, `ssp126`, `ssp245`, and `ssp585`
- member:
  first available realization/member for each model, variable, and experiment
- ocean table/grid:
  `Omon` / `gn`
- sea-ice table/grid:
  `SImon` / `gn` for `siconc`
- historical window:
  `2006-2014`
- future windows:
  `2030-2040`, `2050-2060`, and `2090-2100`

Variables are split by processing dimension:

- 3D ocean stack:
  `thetao`, `so`, `ph`, `o2`, `chl`, `uo`, `vo`, and `zooc`
- 2D diagnostic or sea-ice layers:
  `zos`, `mlotst`, and `siconc`

`siconc` now has a GLORYS present-day baseline path. `zooc` is still a
future/delta-side variable until a trusted current-condition baseline is
defined.

To test or restrict the scan to candidate models:

```bash
SOURCE_IDS="CNRM-ESM2-1 IPSL-CM6A-LR" \
VARS="thetao so o2 chl" TABLE_ID=Omon OUT_PREFIX=candidate_ocean \
Rscript scripts/R/discover_ipcc_esgf_nci_cmip6.R

SOURCE_IDS="CNRM-ESM2-1 IPSL-CM6A-LR" \
VARS=siconc TABLE_ID=SImon OUT_PREFIX=candidate_seaice \
Rscript scripts/R/discover_ipcc_esgf_nci_cmip6.R
```

Outputs are written under `data/manifests/`, including selected first-member
file URLs and model-level coverage summaries. Distinct prefixes keep these scans
separate; they do not automatically replace or merge into the combined manifest.
Without `SOURCE_IDS`, discovery scans available models rather than only the five
production selections listed above. Coverage tables report file overlap with a
window, not complete monthly coverage; the climatology guard checks actual months.

The R fetch helper is dry-run by default:

```bash
MANIFEST=data/manifests/ipcc_esgf_nci_cmip6_ocean_plus_siconc_wget_manifest.csv \
MODELS="CNRM-ESM2-1 IPSL-CM6A-LR MPI-ESM1-2-HR MPI-ESM1-2-LR UKESM1-0-LL" \
Rscript scripts/R/fetch_ipcc_esgf_cmip6_manifest.R
```

To perform real downloads, add `DOWNLOAD=yes`. The target root remains
`/home/SB5/ipcc_esgf/downloads`.

Operational sequence for the current IPCC branch:

1. run [run_temporal_aggregate_regrid.sh](../scripts/runners/ipcc_esgf/run_temporal_aggregate_regrid.sh)
   - reads `/home/SB5/ipcc_esgf/downloads/<model>/<member>/<scenario>/<var>/`
   - writes `/home/SB5/ipcc_esgf/monthly_1deg/<model>/<member>/<scenario>/<var>/parts/`
   - uses `METHOD=auto`
   - auto-selects `remapdis` for curvilinear/unstructured sources and
     `remapbil` for regular lon/lat sources

2. run [run_vertical_interpolate_to_reference.sh](../scripts/runners/ipcc_esgf/run_vertical_interpolate_to_reference.sh)
   - reads `/parts/`
   - writes `/on_glorys/`
   - processes only 3D variables:
     `thetao`, `so`, `ph`, `o2`, `chl`, `uo`, `vo`, and `zooc`
   - 2D variables skip this stage

3. run [run_climatology_window.sh](../scripts/runners/ipcc_esgf/run_climatology_window.sh)
   - reads `/on_glorys/` for 3D variables
   - reads `/parts/` for 2D variables
   - writes `/clim_windows/`
   - historical baseline window: `2006-2014`
   - future windows: `2030-2040`, `2050-2060`, and `2090-2100`

   The existing whole-window climatology remains the default. Monthly
   climatologies are an explicit opt-in and use the same runner:

   ```bash
   CLIMATOLOGY_MODE=monthly \
   WINDOWS="baseline 2030-2040 2050-2060 2090-2100" \
   bash scripts/runners/ipcc_esgf/run_climatology_window.sh
   ```

   `CLIMATOLOGY_MODE=monthly` writes to `clim_monthly/` and produces 12
   independently validated fields for each variable and window:

   - `..._clim_month_01_<window>.nc` through
     `..._clim_month_12_<window>.nc` contain the twelve calendar-month
     climatologies within the requested years.

   Every field must contain exactly one observation per contributing year.
   Before calculation, the worker also rejects missing or duplicate source
   months across the requested January-December interval. All 12 temporary
   results must succeed before any final monthly output is replaced.

   The GLORYS and biogeochemical-hindcast climatology runners accept the same
   `CLIMATOLOGY_MODE=monthly` setting. Their whole-window defaults and existing
   `clim_windows/` outputs are unchanged.

   Run climatology runners directly to see discovery and submission progress.
   Wrapping several runners in `submission="$(...)"` hides their stdout until
   the entire block finishes, even when some jobs have already been submitted.
   The CMIP6 runner applies model, scenario, variable, and member filters during
   discovery, avoiding unrelated directory trees. Each climatology runner logs
   successful submissions immediately to `logs/climatology_submissions.tsv`.
   Its columns are UTC submission time, job ID, dataset label, variable, window,
   and climatology mode. This submission log helps recover IDs after an
   interruption; it does not automatically detect or prevent duplicate jobs.
   Check Slurm and the log before repeating an interrupted submission.

   For GLORYS and hindcast monthly/seasonal runs, the existing monthly-file
   worker processes up to four independent months or seasons concurrently,
   bounded by the allocated CPUs. `CLIM_WORKERS=1` selects serial processing;
   `CLIM_WORKERS=4` uses the standard four-CPU allocation. Reduce concurrency
   if shared-storage throughput declines. CDO writes compressed NetCDF4
   directly; time metadata is updated in place, and top-layer filling reads
   bounded horizontal blocks and writes only blocks requiring changes.
   Logs mark each field's start, finalization, and readiness. All fields must
   finish successfully before publication begins. These settings change
   execution and storage, while retaining the same temporal means and fill rule.

   The CMIP6 time-series worker selects contributing chunks from decoded source
   timestamps. Monthly mode streams selection and merging into CDO `ymonmean`
   and `splitmon`, producing all twelve monthly means in one pass without a
   full merged or selected time-series intermediate. Seasonal mode retains one
   compressed selected window, streams each season-year into `yearmonmean`,
   and reduces up to four seasons concurrently (`CLIM_WORKERS`, bounded by the
   allocation). Both modes write compressed NetCDF4 directly and update only
   time metadata in place. The whole-window calculation keeps its existing path.

   Seasonal climatologies are also explicit opt-in products:

   ```bash
   CLIMATOLOGY_MODE=seasonal \
   WINDOWS="baseline 2030-2040 2050-2060 2090-2100" \
   bash scripts/runners/ipcc_esgf/run_climatology_window.sh
   ```

   This writes four files under `clim_seasonal/`, named
   `..._clim_season_DJF_<window>.nc`, `MAM`, `JJA`, and `SON`. A season year is
   identified by its January year, so DJF 2006 contains December 2005, January
   2006, and February 2006. Every season year must contain exactly three source
   months. The preceding December is consumed directly from the prepared source
   data for DJF and is not published as a thirteenth monthly product. Therefore,
   seasonal production begins only after the predecessor-December coverage
   audit is complete. Seasonal mode consumes December preceding the first
   season year through November of the last season year; the last window-year
   December belongs to the following DJF and is not used. CDO `yearmonmean`
   weights those months using their lengths in the decoded source calendar;
   CDO `timmean` then gives every complete season year equal weight in the final
   climatology. The worker validates every season year and completes all four
   temporary fields before replacing final seasonal outputs. GLORYS and
   biogeochemical-hindcast runners accept the same
   `CLIMATOLOGY_MODE=seasonal` option.

   Monthly and seasonal files use a canonical singleton climatology time
   record. `time:climatology` points to the existing `time_bnds(time,bnds)`
   variable; `time` and `time_bnds` share the same units and
   `proleptic_gregorian` encoding. The coordinate is the midpoint of the first
   and last contributing dates, placing calendar-month products in their named
   month and DJF, MAM, JJA, and SON products in January, April, July, and
   October, respectively. Each worker decodes and verifies those bounds and the
   representative month before publishing any final files.
   The later month-matched delta, downscaling, ensemble, and delivery stages
   must preserve this canonical time record and repeat the same referential,
   encoding, bounds, and representative-month checks before publication.

4. run [run_delta_from_climatologies.sh](../scripts/runners/ipcc_esgf/run_delta_from_climatologies.sh)
   - computes a change field from each discovered future climatology relative
     to historical `2006-2014` climatology
   - writes `/delta_windows/`
   - writes `/delta_windows_0p05/` for GLORYS-target variables:
     `thetao`, `so`, `uo`, `vo`, `zos`, `mlotst`, and `siconc`
   - writes `/delta_windows_0p25/` for hindcast-target variables:
     `chl`, `o2`, and `ph`
   - leaves variables without a trusted baseline, currently `zooc`, at
     `/delta_windows/`
   - uses `log_ratio` deltas for `chl`; other variables use additive deltas
   - guards `chl` log-ratio cells with a tiny positive floor
     (`LOG_RATIO_FLOOR_SPEC=chl=1e-12`) and retains the existing no-change
     treatment for finite invalid/floored inputs
     (`LOG_RATIO_INVALID_POLICY_SPEC=chl=no_change`)
   - accepts multiplicative chlorophyll factors from `0.01` through `100`
     (`LOG_RATIO_MIN_FACTOR_SPEC=chl=0.01`,
     `LOG_RATIO_MAX_FACTOR_SPEC=chl=100`); factors outside those inclusive
     bounds are missing rather than being converted to no change
   - the factor bounds were selected after a 45-combination sensitivity audit:
     they rejected no finite cells in CNRM, IPSL, MPI-HR, or MPI-LR, and
     rejected 61,019 of 16,728,597 UKESM cells (0.365%) across three scenarios
     and three future windows
   - carries a categorical `<variable>_log_ratio_qc_valid` mask through both
     remapping stages with nearest-neighbor interpolation; operational coastal
     and shallow-level filling cannot restore deliberately rejected cells
   - now targets exact expected climatology filenames instead of picking the
     first wildcard match in the directory

   For month-matched changes, set `CLIMATOLOGY_MODE=monthly` and
   `DELTA_SCRATCH_ROOT=/home/hpc-scratch/ibrito/cesmle-ocn-fetch`.
   This mode reads historical and future `clim_monthly/` products, checks all
   requested monthly filenames before submitting anything, and submits one job
   per model/member/scenario/variable/future window. Each job checks all twelve
   input pairs' month, contributing-year count, dates, and canonical time encoding,
   then processes January through December sequentially. Each pair must have
   identical spatial coordinates and scientific units. Historical and future
   time coordinates intentionally differ; arithmetic pairs the same named month
   positionally rather than aligning their dates.

   Monthly native changes go to `delta_monthly/`; remapped changes go to
   `delta_monthly_0p05/` for GLORYS variables and `delta_monthly_0p25/` for
   hindcast variables. Filenames contain `_month_MM_delta_` followed by the
   future and historical windows. The existing additive and chlorophyll
   log-ratio/QC policies are unchanged. Whole-period mode remains the default
   and retains the existing `delta_windows*` paths.

   Monthly delta jobs copy only the two small climatology inputs for the current
   month into a private scratch workspace, calculate and remap there, and copy
   completed products to temporary SB5 publication directories before replacing
   each final file. A per-variable/window output lock rejects concurrent writers.
   Existing accepted files survive calculation or copy-back failures; publication
   is per file, not a transaction across all months or resolutions. Private delta
   workspaces are removed on normal completion, errors, and handled termination;
   a node failure may require checking and removing a stale lock. Retained
   climatology input caches are not modified. Delta provenance identifies the
   canonical source files, and both native and remapped products preserve the
   future month's exact climatology time/bounds encoding.

   Example batch (two models, ten variables, three future windows = 60 jobs;
   12 monthly pairs per job):

   ```bash
   CLIMATOLOGY_MODE=monthly \
   DELTA_SCRATCH_ROOT=/home/hpc-scratch/ibrito/cesmle-ocn-fetch \
   MODELS="CNRM-ESM2-1 IPSL-CM6A-LR" SCENARIOS=ssp585 \
   VARS="thetao so ph o2 chl uo vo zos mlotst siconc" \
   WINDOWS="2030-2040 2050-2060 2090-2100" \
   EXCLUDE_NODES="hpc-09.grit.ucsb.edu,hpc-13.grit.ucsb.edu,hpc-17.grit.ucsb.edu" \
   bash scripts/runners/ipcc_esgf/run_delta_from_climatologies.sh
   ```

   Before production, run the existing safeguards with the installed cluster
   environment (no downloads or Slurm submissions):

   ```bash
   python3 scripts/tools/test_pipeline_safeguards.py \
     MonthlyDeltaRunnerTests MonthlyDeltaBatchTests \
     SafeguardTests.test_real_delta_calculations \
     SafeguardTests.test_invalid_delta_preserves_old_output \
     SafeguardTests.test_log_ratio_factor_bounds_mask_extremes \
     SafeguardTests.test_monthly_deltas_scratch_arithmetic_remap_and_time \
     SafeguardTests.test_monthly_delta_rejects_wrong_month_before_copy_or_publication \
     SafeguardTests.test_monthly_delta_rejects_units_and_preserves_previous_output
   ```

Relevant runners:

- [run_temporal_aggregate_regrid.sh](../scripts/runners/ipcc_esgf/run_temporal_aggregate_regrid.sh)
- [run_vertical_interpolate_to_reference.sh](../scripts/runners/ipcc_esgf/run_vertical_interpolate_to_reference.sh)
- [run_climatology_window.sh](../scripts/runners/ipcc_esgf/run_climatology_window.sh)
- [run_delta_from_climatologies.sh](../scripts/runners/ipcc_esgf/run_delta_from_climatologies.sh)

### IPCC / ESGF To Trusted Baselines

Current logic:

The IPCC/ESGF final add wrapper routes variables by trusted baseline family.

GLORYS-target variables follow the CESM-to-GLORYS anomaly/add logic:

1. use GLORYS12v1 `0.05 x 0.05` climatology as the trusted baseline
2. use IPCC/ESGF change fields already regridded to the GLORYS `0.05 x 0.05`
   grid
3. add the change field directly to the GLORYS baseline without another anomaly
   remap
4. fill anomaly coastal gaps inside the GLORYS baseline finite mask
5. apply configured scale conversions and physical bounds for bounded
   variables
6. write only the native downscaled output at `0.05 x 0.05`

Three GLORYS-target variables need explicit final-stage handling:

- `siconc`: GLORYS stores sea-ice concentration as a fraction (`0-1`), while
  the CMIP/IPCC `siconc` climatologies and deltas are in percent
  (`0-100`). The final add step therefore scales `siconc` anomalies by `0.01`
  before adding them to the GLORYS baseline, then bounds the final product to
  `[0, 1]`.
- `mlotst`: GLORYS and CMIP/IPCC mixed-layer thickness are both in meters, so
  the additive anomaly is on the correct scale. Large negative anomalies can
  still push shallow baseline cells below zero, so the final product is bounded
  to `>= 0 m`.
- `so`: GLORYS and CMIP/IPCC salinity units are equivalent (`1e-3` / `0.001`).
  The final product is bounded to `>= 0` to remove rare shallow/coastal
  additive-overshoot cells.

Hindcast-target variables use the GLORYS-coast-filled BGC hindcast branch:

1. use the GLORYS-coast-filled hindcast biogeochemistry climatology at
   `0.05 x 0.05` as the trusted baseline
2. use IPCC/ESGF change fields regridded to the hindcast `0.25 x 0.25`
   anomaly grid
3. remap those change fields to the trusted hindcast baseline grid
4. fill missing anomaly cells inside the GLORYS wet mask plus any cells that
   are already valid in the fixed hindcast baseline
   - for current IPCC/ESGF biogeochemistry, remaining missing anomaly cells
     inside that allowed domain are forced complete with a local propagation
     fallback
5. add the repaired anomaly to the already GLORYS-coast-filled hindcast
   baseline
6. if the final product still has missing top layers, fill them from the first
   deeper level with valid values
7. write the native downscaled output at `0.05 x 0.05`
8. also regrid the downscaled product to `0.25 x 0.25`

Expected inputs:

- GLORYS baseline climatologies:
  `/home/SB5/reanalysis/glorys12v1/monthly_0p05/<var>/clim_windows/*.nc`
- GLORYS-target IPCC/ESGF change-field files already regridded to
  `0.05 x 0.05`:
  `/home/SB5/ipcc_esgf/monthly_1deg/<model>/<member>/<scenario>/<var>/delta_windows_0p05/*.nc`
- GLORYS-coast-filled hindcast baseline climatologies:
  `/home/SB5/reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p05_glorys_coast/<var>/clim_windows/*.nc`
- hindcast-target IPCC/ESGF change-field files already regridded to
  `0.25 x 0.25`:
  `/home/SB5/ipcc_esgf/monthly_1deg/<model>/<member>/<scenario>/<var>/delta_windows_0p25/*.nc`

Downscaled outputs are organized as:

```text
/home/SB5/downscaled/
└── <model>/
    └── <realization>/
        └── <scenario>/
            └── <var>/
                ├── 0p25/
                │   ├── 2030-2040/
                │   ├── 2050-2060/
                │   └── 2090-2100/
                └── 0p05/
                    ├── 2030-2040/
                    ├── 2050-2060/
                    └── 2090-2100/
```

Example:

```text
/home/SB5/downscaled/CNRM-ESM2-1/r1i1p1f2/ssp585/chl/0p05/2050-2060/
```

Operational sequence for this final stage:

1. run [run_add_anomaly_to_baseline_with_coastal_fill.sh](../scripts/runners/ipcc_esgf_to_hindcast/run_add_anomaly_to_baseline_with_coastal_fill.sh)
   - explicit `CLIMATOLOGY_MODE=monthly` reads `clim_monthly/` baselines and
     matching `delta_monthly_0p05/` or `delta_monthly_0p25/` changes; whole-period
     inputs and output paths remain the default
   - monthly mode requires `ADD_SCRATCH_ROOT`, checks all requested source groups
     and monthly filenames before submitting any jobs, and submits one job per
     variable and future window; two models with ten variables and three windows
     therefore produce 60 jobs, each processing twelve monthly pairs sequentially
   - copies each month's baseline, anomaly and optional GLORYS mask to a private
     scratch workspace, runs the existing addition/fill worker there, and publishes
     finished products to SB5 with output locks and temporary publication files
   - shares the pair-orchestration helper already used by monthly deltas, without
     changing the additive/log-ratio formulas, chlorophyll QC, coastal-fill policy,
     sea-ice anomaly scale or output bounds
   - uses matching monthly GLORYS masks for BGC variables; prepared coastal
     baselines are reused with `FILL_BASELINE_COASTAL_GAPS=no`
   - writes `.../<var>/0p05/<window>/monthly/` and, for BGC variables, the matching
     `0p25/<window>/monthly/` product; filenames include `_month_MM_`
   - retains the future month's canonical time/bounds and contributing-year count,
     and records canonical baseline/anomaly/mask paths in global provenance attrs
   - retained climatology caches and source SB5 baselines/deltas are not modified;
     these newly downscaled products still require independent validation
   - monthly/scratch mode requires native output and currently rejects optional
     debug filled-anomaly output (`WRITE_NATIVE_OUTPUT=yes`, `WRITE_FILLED_ANOM=no`)

   After the paired monthly regression checks, submit a two-model production
   batch with the existing wrapper:

   ```bash
   CLIMATOLOGY_MODE=monthly \
   ADD_SCRATCH_ROOT=/home/hpc-scratch/ibrito/cesmle-ocn-fetch \
   MODELS="CNRM-ESM2-1 IPSL-CM6A-LR" MEMBER=auto SCENARIOS=ssp585 \
   VARS="thetao so ph o2 chl uo vo zos mlotst siconc" \
   WINDOWS="2030-2040 2050-2060 2090-2100" \
   EXCLUDE_NODES="hpc-09.grit.ucsb.edu,hpc-13.grit.ucsb.edu,hpc-17.grit.ucsb.edu" \
   bash scripts/runners/ipcc_esgf_to_hindcast/run_add_anomaly_to_baseline_with_coastal_fill.sh
   ```

   Run the installed-cluster fixture checks before this first monthly addition
   batch: `MonthlyDownscalingRunnerTests`, `MonthlyAdditionBatchTests`, the
   existing `MonthlyDeltaRunnerTests`/`MonthlyDeltaBatchTests`, and
   `SafeguardTests.test_monthly_downscaling_arithmetic_qc_time_and_scratch`,
   `SafeguardTests.test_monthly_deltas_scratch_arithmetic_remap_and_time`,
   `SafeguardTests.test_log_ratio_qc_mask_survives_operational_fill`, and
   `SafeguardTests.test_remap_restores_climatology_time_encoding` in
   `scripts/tools/test_pipeline_safeguards.py`. These create only temporary
   fixtures and mocked submissions, not production jobs. Baseline validation
   may overlap production, but both baseline and final product checks must pass
   before treating the downscaled output as validated.
   - reads GLORYS baseline climatology files from
     `/home/SB5/reanalysis/glorys12v1/monthly_0p05` for
     `thetao`, `so`, `uo`, `vo`, `zos`, `mlotst`, and `siconc`
   - reads GLORYS-coast hindcast baseline climatology files from
     `/home/SB5/reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p05_glorys_coast`
     for `chl`, `o2`, and `ph`
   - reads GLORYS-target IPCC/ESGF delta files from member-aware
     `delta_windows_0p05/` trees under `/home/SB5/ipcc_esgf/monthly_1deg`
   - reads hindcast-target IPCC/ESGF delta files from member-aware
     `delta_windows_0p25/` trees under `/home/SB5/ipcc_esgf/monthly_1deg`
   - leaves variables without a configured trusted baseline, currently `zooc`,
     at the delta stage
   - writes to `/home/SB5/downscaled/<model>/<realization>/<scenario>/<var>/`
   - for GLORYS-target variables, adds `0.05` anomalies directly to GLORYS
     `0.05` baselines
   - for hindcast-target variables, remaps the anomaly to the GLORYS-coast
     hindcast `0.05` grid
   - fills anomaly coastal gaps inside the target baseline wet mask; hindcast
     BGC variables use the GLORYS `thetao` mask for GLORYS-coast filling
   - computes fixed baseline plus fixed anomaly
   - scales `siconc` anomalies by `0.01` before addition because CMIP/IPCC
     `siconc` deltas are percentage points and the GLORYS baseline is a
     fraction
   - bounds final `siconc` to `[0, 1]`, final `mlotst` to `>= 0`, and final
     `so` to `>= 0`
   - then fills top missing layers dynamically in the final output
   - writes the native downscaled output at `0.05`
   - also writes a `0.25` product using `remapdis` only for hindcast-target
     variables
   - now targets exact expected baseline and delta filenames instead
     of selecting the first wildcard match

Important note:

- the top-layer fill is now dynamic rather than hard-coded
- it is applied after baseline plus anomaly, on the final downscaled output
- if only the first top layer is missing, only that layer is filled
- if the first several top layers are missing, all missing top layers are
  filled from the first deeper level that contains valid values
- this generalizes the older CESM-to-GLORYS logic, where the top 4 levels were
  always replaced from a fixed deeper layer before addition

Relevant runner:

- [run_add_anomaly_to_baseline_with_coastal_fill.sh](../scripts/runners/ipcc_esgf_to_hindcast/run_add_anomaly_to_baseline_with_coastal_fill.sh)

The older non-coastal IPCC/ESGF runner is preserved under
`legacy/deprecated/` for reference only.

#### Coastal-fill variant of the final addition step

The current production downscaling path now uses the coastal-fill final
addition/downscaling worker when the goal is to preserve the trusted target
coastline more faithfully in the final product.

Core worker:

- [add_anomaly_to_baseline_with_coastal_fill.slurm.sh](../scripts/core/add_anomaly_to_baseline_with_coastal_fill.slurm.sh)

What this worker changes relative to the generic adder:

- it can optionally remap the anomaly to the trusted target baseline grid
  before addition
- it can optionally fill anomaly gaps only within the trusted target wet mask
  or an external mask such as the GLORYS `thetao` wet mask
- it can optionally fill baseline gaps before addition, but this is now off by
  default for IPCC/ESGF biogeochemistry because the baseline root is already
  `/home/SB5/reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p05_glorys_coast`
- it now supports multiple anomaly-fill methods, including
  `distance_weighted`
- it can optionally require complete anomaly coverage inside the allowed wet
  mask with `COASTAL_FILL_REQUIRE_COMPLETE=yes`
- it can optionally scale anomalies by output variable with
  `ANOMALY_SCALE_SPEC`, e.g. `siconc:0.01`
- it can optionally bound final outputs by variable with
  `OUTPUT_BOUNDS_SPEC`, e.g. `mlotst:0: siconc:0:1 so:0:`
- it still applies the dynamic top-layer fill after baseline plus anomaly
- it can still optionally regrid the final downscaled output afterward

Methodological note:

- the trusted target can be hindcast, GLORYS, or another current-conditions
  product
- the trusted target baseline file defines the horizontal grid and vertical
  levels
- an external GLORYS wet mask can define the ocean/coastline domain where fill
  is allowed; this is the current IPCC/ESGF biogeochemistry default
- when an external mask is used, the active fill domain is the union of that
  mask and cells already valid in the trusted baseline. This keeps the final
  output from dropping cells that the GLORYS-coast-filled hindcast baseline
  already owns, even if a mask slice has a small mismatch.
- the current IPCC/ESGF biogeochemistry path applies GLORYS-mask coastal fill
  twice in separate steps:
  1. while building the full hindcast baseline root
     `/home/SB5/reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p05_glorys_coast`
  2. while repairing remapped IPCC/ESGF anomaly gaps before adding them to that
     baseline
- the fill is applied to the baseline product and to the anomaly product, not
  to the final absolute field after addition
- the current default method is distance-weighted fill on the trusted target
  grid and allowed wet mask, intended to reduce unresolved empty coastal target
  cells more smoothly than a pure nearest-value fill
- the current implementation keeps that same distance-weighted philosophy but
  speeds it up by reusing precomputed local donor geometry on the trusted
  target mask, rather than recomputing donor neighborhoods from scratch for
  each missing coastal cell
- donor values are read from the original finite source field for each fill
  pass; cells created by interpolation are not allowed to become donors in the
  same pass
- for current IPCC/ESGF biogeochemistry, `COASTAL_FILL_REQUIRE_COMPLETE=yes`
  is enabled by default after that bounded fill. This is a deliberate
  force-complete fallback: any anomaly cells still missing inside the allowed
  GLORYS-plus-baseline domain are filled by local propagation from neighboring
  already-repaired anomaly cells so the final future product keeps the same
  coastal domain as the fixed hindcast baseline.
- if local propagation still cannot find any connected anomaly donor,
  `COASTAL_FILL_COMPLETE_FALLBACK_VALUE=0` assigns a zero anomaly to the
  remaining allowed-domain cells. In the additive workflow this means the fixed
  hindcast baseline is carried forward unchanged at those cells.
- the force-complete fallback is a methodological assumption. It prioritizes
  shared GLORYS-mask coverage for coastal species products over leaving tiny
  unresolved IPCC/ESGF anomaly holes as missing values. The zero-anomaly
  fallback is stronger than interpolation: it assumes no modeled future change
  where no anomaly donor exists. This is not a conservative remapping method
  and should be revisited if coastal anomaly gradients become a central
  validation target.
- the code comments also document possible later conservative variants, such as
  only filling cells adjacent to originally valid anomaly cells or reducing the
  effective fill distance

Current coastal-fill controls exposed by the runners:

- `COASTAL_FILL_METHOD`
  - `nearest`
  - `distance_weighted` (current default)
- `COASTAL_FILL_MAX_STEPS`
  - maximum donor search radius in grid-cell steps
- `COASTAL_FILL_WEIGHT_POWER`
  - inverse-distance weighting exponent for the distance-weighted method
- `COASTAL_FILL_MIN_DONORS`
  - target minimum donor count for the distance-weighted method
- `COASTAL_FILL_REQUIRE_COMPLETE`
  - `yes` forces remaining missing anomaly cells inside the wet mask to be
    locally propagated after the bounded fill
  - generic default is `no`
  - current IPCC/ESGF biogeochemistry wrapper default is `yes`
- `COASTAL_FILL_COMPLETE_FALLBACK_VALUE`
  - numeric fallback assigned to any anomaly cells still missing after local
    propagation when complete coverage is required
  - current IPCC/ESGF biogeochemistry wrapper default is `0`

The existing unit/depth audit is also the preflight check for add-stage scale
and bounds assumptions. Before running the final add step for a new model, run
[audit_units_and_depths.sh](../scripts/tools/audit_units_and_depths.sh) and review
these columns:

- `suggested_anomaly_scale`
- `suggested_output_bounds`
- `add_stage_status`

This keeps the pipeline sequence unchanged while still flagging model-specific
cases such as percent-vs-fraction `siconc` or nonnegative physical variables
that can need final bounds after additive anomaly application.

Runner layout for this coastal-fill branch:

- general configurable runner:
  [run_add_anomaly_to_trusted_baseline_with_coastal_fill.sh](../scripts/runners/downscaling/run_add_anomaly_to_trusted_baseline_with_coastal_fill.sh)
- IPCC/ESGF to hindcast wrapper:
  [run_add_anomaly_to_baseline_with_coastal_fill.sh](../scripts/runners/ipcc_esgf_to_hindcast/run_add_anomaly_to_baseline_with_coastal_fill.sh)
- historical CESM to GLORYS wrapper:
  [run_add_anomaly_to_baseline_with_coastal_fill.sh](../legacy/deprecated/scripts/runners/cesm_to_glorys/run_add_anomaly_to_baseline_with_coastal_fill.sh)

Important CESM/GLORYS note:

- the historical CESM -> GLORYS coastal-fill path uses a dedicated variable-level
  worker:
  [add_cesm_members_to_glorys_with_coastal_fill.slurm.sh](../legacy/deprecated/scripts/core/add_cesm_members_to_glorys_with_coastal_fill.slurm.sh)
- this restores the legacy CESM -> GLORYS launch behavior:
  one Slurm job per variable, with member anomaly files processed inside that
  job
- this is intentionally different from the hindcast coastal-fill wrapper,
  which submits one job per variable-window combination
- the retained CESM coastal-fill worker writes member-aware outputs under:
  `/home/SB5/downscaled/cesm_f09_g16/<member>/rcp85/<var>/0p05/<window>/`
  while preserving the full original CESM member string in each filename

Why the runner structure is split this way:

- `scripts/runners/downscaling/` holds the general configurable launcher
- `scripts/runners/ipcc_esgf_to_hindcast/` keeps the current IPCC/ESGF ->
  hindcast production entrypoint
- `legacy/deprecated/scripts/runners/cesm_to_glorys/` keeps the archived historical CESM -> GLORYS
  reproduction entrypoint

This keeps the method generic while leaving the day-to-day launchers in the
source-to-target workflow directories where they are easiest to remember.

## Curated Product Pipeline

After the main scientific workflow produces the final downscaled outputs, the
repository now also supports curated delivery/export trees.

### Curated 3D product tree

Built with:

- [organize_ocean_downscaling_products.sh](../scripts/tools/organize_ocean_downscaling_products.sh)
- [run_organize_ocean_downscaling_products.sh](../scripts/runners/products/run_organize_ocean_downscaling_products.sh)
- [derive_current_speed_products.sh](../scripts/tools/derive_current_speed_products.sh)
- [run_derive_current_speed_products.sh](../scripts/runners/products/run_derive_current_speed_products.sh)
- [build_ocean_downscaling_ensemble_products.sh](../scripts/tools/build_ocean_downscaling_ensemble_products.sh)
- [run_build_ocean_downscaling_ensemble_products.sh](../scripts/runners/products/run_build_ocean_downscaling_ensemble_products.sh)
- [audit_ocean_downscaling_product_integrity.sh](../scripts/tools/audit_ocean_downscaling_product_integrity.sh)
- [run_audit_ocean_downscaling_product_integrity.sh](../scripts/runners/products/run_audit_ocean_downscaling_product_integrity.sh)

Current source roots:

- all future products are read from the final downscaled archive:
  `/home/SB5/downscaled/<model>/<realization>/<scenario>/<var>/...`
- for current IPCC/ESGF biogeochemistry products, this includes paths such as
  `/home/SB5/downscaled/CNRM-ESM2-1/r1i1p1f2/ssp585/chl/...`
- retained CESM physical products use paths such as
  `/home/SB5/downscaled/cesm_f09_g16/001/rcp85/thetao/...`
- `/home/SB5/downscaled_rcp85/<var>/...` is retained only as a legacy fallback
  while older outputs are still present

By default, `MODEL=auto`, `REALIZATION=auto`, and `SCENARIO=auto` copy every
matching future product for each variable/window. Set selectors explicitly to
copy only one branch:

```bash
MODEL=CNRM-ESM2-1 REALIZATION=r1i1p1f2 SCENARIO=ssp585 ./scripts/runners/products/run_organize_ocean_downscaling_products.sh
```

The Slurm runner can also be scoped to a subset of variables, scopes, and
future windows. For example, to refresh only `chl`, `o2`, and `ph`
baseline/current products plus the three CNRM future windows after rebuilding
the GLORYS-coast biogeochemistry products:

```bash
ORGANIZE_SCOPES="baseline future" \
BASELINE_VARS="chl o2 ph" \
VARS="chl o2 ph" \
WINDOWS="2030-2040 2050-2060 2090-2100" \
MODEL=CNRM-ESM2-1 \
REALIZATION=r1i1p1f2 \
SCENARIO=ssp585 \
HINDCAST_0P05_ROOT=/home/SB5/reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p05_glorys_coast \
DOWNSCALED_ROOT=/home/SB5/downscaled \
PRODUCT_ROOT=/home/SB5/ocean_downscaling_products \
OVERWRITE=yes \
bash scripts/runners/products/run_organize_ocean_downscaling_products.sh
```

For one CESM member:

```bash
EXCLUDE_FUTURE_MODELS="" MODEL=cesm_f09_g16 REALIZATION=002 SCENARIO=rcp85 ./scripts/runners/products/run_organize_ocean_downscaling_products.sh
```

The organizer is incremental by default and compares each existing file with its
source. Identical files are skipped; missing files in partial directories are
copied. Differing files fail unless `OVERWRITE=yes`. Missing requested inputs fail
with the default `STRICT_INPUTS=yes`. To refresh differing curated products, run with:

```bash
OVERWRITE=yes ./scripts/runners/products/run_organize_ocean_downscaling_products.sh
```

After `uo` and `vo` are present in the curated tree, derive scalar current
speed products:

```bash
DERIVE_SCOPES="baseline future" \
MODELS="CNRM-ESM2-1 IPSL-CM6A-LR MPI-ESM1-2-HR MPI-ESM1-2-LR UKESM1-0-LL" \
EXCLUDE_MODELS="cesm_f09_g16 legacy_downscaled_rcp85 ensemble" \
SCENARIOS="ssp126 ssp245 ssp585" \
WINDOWS="2030-2040 2050-2060 2090-2100" \
RESOLUTIONS="0p05" \
EXCLUDE_NODES="hpc-18.grit.ucsb.edu" \
OVERWRITE=yes \
bash scripts/runners/products/run_derive_current_speed_products.sh
```

Then build the ensemble for the derived scalar itself:

```bash
VARS="current_speed" \
RESOLUTIONS="0p05" \
MODELS="CNRM-ESM2-1 IPSL-CM6A-LR MPI-ESM1-2-HR MPI-ESM1-2-LR UKESM1-0-LL" \
EXCLUDE_MODELS="cesm_f09_g16 legacy_downscaled_rcp85 ensemble" \
EXCLUDE_NODES="hpc-18.grit.ucsb.edu" \
OVERWRITE=yes \
bash scripts/runners/products/run_build_ocean_downscaling_ensemble_products.sh
```

Expected output root:

```text
/home/SB5/ocean_downscaling_products/
├── baseline/
│   ├── chl/
│   │   ├── 0p25/
│   │   └── 0p05/
│   ├── o2/
│   │   ├── 0p25/
│   │   └── 0p05/
│   ├── ph/
│   │   ├── 0p25/
│   │   └── 0p05/
│   ├── mlotst/
│   │   └── 0p05/
│   ├── so/
│   │   └── 0p05/
│   ├── thetao/
│   │   └── 0p05/
│   ├── uo/
│   │   └── 0p05/
│   ├── vo/
│   │   └── 0p05/
│   ├── current_speed/
│   │   └── 0p05/
│   └── zos/
│       └── 0p05/
└── future/
    └── <model>/
        └── <realization>/
            └── <scenario>/
                └── <var>/
                    └── <window>/
                        ├── 0p05/
                        └── 0p25/
```

Model-ensemble products are written into the same future grammar:

```text
/home/SB5/ocean_downscaling_products/future/ensemble/
├── model_mean/
│   └── <scenario>/<var>/<window>/<resolution>/
└── model_sd/
    └── <scenario>/<var>/<window>/<resolution>/
```

Notes:

- `current_speed` is a derived scalar velocity product computed from curated
  `uo` and `vo` with `sqrt(uo^2 + vo^2)`, units `m s-1`, and CF
  `standard_name=sea_water_speed`
- derive `current_speed` for baseline and individual future model products
  before building the `current_speed` ensemble; ensemble spread should be
  calculated from per-model current-speed products, not from
  `sqrt(model_sd(uo)^2 + model_sd(vo)^2)`
- downscaled future products are stamped with climatology-window time metadata:
  a singleton `time` coordinate at the window midpoint and `time_bnds` spanning
  the configured window. This prevents future climatology products from
  inheriting the 2006-2014 trusted-baseline time coordinate.
- audit the curated tree for filename/path/time consistency with:
  `run_audit_ocean_downscaling_product_integrity.sh`; `FAIL_ON_ISSUE=yes`
  is the default. `FAIL_ON_ISSUE=no` is an exploratory reporting override
- `baseline/` stores curated climatological reference products
- baseline products are now organized by resolution when available
- biogeochemistry variables can include both `0p25` and derived `0p05`
  hindcast baseline products; the current preferred `0p05` baseline source is
  the GLORYS-coast-filled hindcast root
- `thetao`, `so`, `uo`, `vo`, `zos`, `mlotst`, and `siconc` contribute `0p05` baseline
  products from the GLORYS reference branch when those climatologies exist
- default baseline variables are:
  `chl`, `o2`, `ph`, `thetao`, `so`, `uo`, `vo`, `zos`, `mlotst`, and
  `siconc`
- default future variables are:
  `thetao`, `so`, `ph`, `o2`, `chl`, `uo`, `vo`, `zooc`, `zos`, `mlotst`,
  and `siconc`
- `zooc` has no configured trusted baseline and normally stops at delta. Its
  presence in the future filter allows custom products to be discovered; absent
  diagnostic-only outputs are skipped, and it is not a baseline default
- `future/` stores curated future/downscaled products
- future products preserve model, realization/member-or-statistic, scenario,
  variable, window, and resolution
- ensemble products preserve the same grammar with `ensemble` as the model and
  `model_mean`, `model_sd`, or `model_count` in the realization/statistic slot
- downstream depth, layer, pelagic, GeoTIFF, Parquet, and by-depth CSV runners
  accept `FUTURE_MODELS="<model1> ... ensemble"` and
  `EXCLUDE_FUTURE_MODELS="<model>"` so derived products can include the CMIP6
  model branches plus ensemble products while explicitly skipping legacy
  branches such as `cesm_f09_g16`
- `model_mean` is computed with CDO `ensmean`; `model_sd` is computed with CDO
  `ensstd1`, the sample standard deviation normalized by `n - 1`
- `model_count` records the number of non-missing model values at every cell;
  use it to identify where a masked individual-model value reduced ensemble
  support
- `cesm_f09_g16`, `legacy_downscaled_rcp85`, and existing `ensemble` products
  are excluded from new ensemble calculations by default
- the runner now submits one Slurm job per curated subtree:
  - `baseline/<var>`
  - `future/<var>/<window>` copy tasks, which may populate multiple
    `future/<model>/<realization>/<scenario>/...` branches when selectors are
    left as `auto`
- within each submitted job, the tool can copy multiple NetCDF files in
  parallel using the allocated CPUs
- identical destination NetCDF files are skipped; differing files fail unless
  `OVERWRITE=yes`
- future branches preserve both `0p25` and `0p05` products
  under each future window when that layout exists
- the tool copies files; it does not move or delete the original workflow trees

### Original Derived Hindcast Baseline 0.05 Tree

Built with:

- [remap_hindcast_baseline_to_0p05.sh](../scripts/tools/remap_hindcast_baseline_to_0p05.sh)
- [run_remap_hindcast_baseline_to_0p05.sh](../scripts/runners/products/run_remap_hindcast_baseline_to_0p05.sh)

Expected output root:

```text
/home/SB5/reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p05/
└── <var>/
    └── clim_windows/
```

Notes:

- derives `0.05 x 0.05` hindcast baseline climatologies from the existing
  hindcast `0.25 x 0.25` climatology tree
- remaps to the same GLORYS `0.05` grid description, but does not fill the
  hindcast coastline to the GLORYS wet mask
- keeps the same variable-folder and `clim_windows/` structure under a new
  top-level root
- the runner submits one Slurm job per variable directory
- variable directories are auto-detected by requiring `clim_windows/`, so
  temporary folders such as `tmp/` are excluded
- output filenames add the suffix `_grid_0p05_global.nc`
- uses `cdo` remapping
- uses the repository-standard grid-type detection logic:
  - `remapbil` for regular lon/lat sources
  - `remapdis` for curvilinear/unstructured sources
- parallelizes at the file level by default, using the allocated Slurm CPUs

This original `0p05` root is kept for reproducibility and comparison. The
current preferred biogeochemistry baseline for downscaling is the
GLORYS-coast-filled root described below.

### GLORYS-Coast Hindcast Baseline 0.05 Tree

Built with:

- [remap_hindcast_baseline_to_0p05_glorys_coast.sh](../scripts/tools/remap_hindcast_baseline_to_0p05_glorys_coast.sh)
- [run_remap_hindcast_baseline_to_0p05_glorys_coast.sh](../scripts/runners/products/run_remap_hindcast_baseline_to_0p05_glorys_coast.sh)

Expected output root:

```text
/home/SB5/reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p05_glorys_coast/
└── <var>/
    └── clim_windows/
```

Notes:

- derives an all-variable `0.05 x 0.05` hindcast biogeochemistry baseline from
  the existing `0.25 x 0.25` hindcast climatology tree
- first remaps each variable to the GLORYS `0.05` grid with `cdo`
- then fills missing coastal cells inside the GLORYS wet mask, currently using:
  `/home/SB5/reanalysis/glorys12v1/monthly_0p05/thetao/clim_windows/glorys12v1_thetao_clim_2006-2014.nc`
- `COASTAL_FILL_REQUIRE_COMPLETE=yes` is now the default for this GLORYS-coast
  baseline builder. After the bounded nearest or distance-weighted fill, any
  remaining GLORYS-wet baseline gaps are locally propagated from neighboring
  finite baseline values. If disconnected mask breaks still remain, the final
  fallback uses the nearest finite baseline donor in the same 2-D field. This
  is intentionally not a zero fallback.
- keeps the same variable-folder and `clim_windows/` structure:
  `chl`, `fe`, `no3`, `nppv`, `o2`, `ph`, `phyc`, `po4`, and `si` are
  expected when all current hindcast biogeochemistry variables are present
- output filenames add the suffix `_grid_0p05_global.nc`
- the runner submits one Slurm job per variable directory
- `EXCLUDE_NODES` or `SBATCH_EXCLUDE` can be set to pass an `--exclude` list to
  `sbatch` when a cluster node is unhealthy
- outputs are NetCDF4/zlib-compressed, so file size differences from the
  original `0p05` tree are expected; use valid/missing cell counts for coverage
  checks
- this root is now the default `BASELINE_ROOT` for the IPCC/ESGF-to-hindcast
  coastal-fill downscaling runners

### Curated depth-layer NetCDF tree

Built with:

- [aggregate_ocean_downscaling_products_by_depth_bins.sh](../scripts/tools/aggregate_ocean_downscaling_products_by_depth_bins.sh)
- [run_aggregate_ocean_downscaling_products_fine_layers.sh](../scripts/runners/products/run_aggregate_ocean_downscaling_products_fine_layers.sh)

Expected output root:

```text
/home/SB5/ocean_downscaling_products_layers/
├── baseline/
│   └── <var>/<resolution>/
└── future/
    └── <model>/<realization>/<scenario>/<var>/<window>/<resolution>/
```

Notes:

- mirrors the curated `baseline/future` structure, including model,
  realization/member/statistic, scenario, window, and resolution for future
  products
- each 3D NetCDF file becomes one NetCDF file per fine depth interval
- the runner submits one job per main subtree:
  - `baseline/<var>`
  - `future/<model>`
- within each submitted job, the tool still parallelizes over files
- `VARS`, `INCLUDE_BASELINE`, and `INCLUDE_FUTURE` can limit regeneration to
  one variable and scope; this is useful for refreshing a derived product
  without rebuilding every layer
- `OVERWRITE=no` by default skips existing layer products; set
  `OVERWRITE=yes` to refresh them
- current intervals are left-closed and right-open:
  - `[0,25)`
  - `[25,50)`
  - `[50,100)`
  - `[100,200)`
  - `[200,400)`
  - `[400,600)`
  - `[600,800)`
  - `[800,1000)`
  - `[1000,1500)`
  - `[1500,2000)`
  - `[2000,3000)`
  - `[3000,4000)`
  - `[4000,5000)`
  - `[5000,6000)`
- if a bin contains multiple levels, the tool computes a thickness-weighted
  vertical mean
- if a bin contains one level, that level is emitted directly using the
  layer-range filename
- vertical weights come from explicit bounds when present, or reconstructed
  bounds derived from the depth-center coordinate when bounds are absent
- retained longitude, latitude, time, and other coordinates preserve their CF
  attributes after weighted aggregation so NetCDF readers can identify the
  spatial axes and climatology bounds
- the tool adds output metadata including:
  - `depth_bin_label`
  - `depth_bin_lower_m`
  - `depth_bin_upper_m`
  - `depth_bin_mode`
  - `vertical_aggregation_method`
  - `vertical_bounds_source`
- the current tool uses file-level parallelism and is configured to use `5`
  CPUs per Slurm task
- output filenames follow patterns such as:
  - `global_ocean_biogeochemistry_hindcast_chl_clim_2006-2014_layer_0000_0025m.nc`
  - `ipcc_esgf_CNRM-ESM2-1_ssp585_r1i1p1f2_to_hindcast_chl_downscaled_2050-2060_grid_0p05_global_layer_1000_1500m.nc`

Method note:

- this workflow assumes that products on the shared GLORYS-like depth grid can
  be thickness-weighted using either explicit vertical bounds or, when those
  bounds are absent, bounds reconstructed from the depth-center coordinate
- that assumption applies broadly to any product using this common vertical
  grid in the repository, not only to the downscaled products
- for the current example files tracked in `legacy/`, explicit vertical bounds
  were not present, so reconstructed bounds are the expected default behavior

### Curated pelagic-zone NetCDF tree

Built with:

- [aggregate_ocean_downscaling_products_by_depth_bins.sh](../scripts/tools/aggregate_ocean_downscaling_products_by_depth_bins.sh)
- [run_aggregate_ocean_downscaling_products_pelagic_layers.sh](../scripts/runners/products/run_aggregate_ocean_downscaling_products_pelagic_layers.sh)

Expected output root:

```text
/home/SB5/ocean_downscaling_products_pelagic/
├── baseline/
│   └── <var>/<resolution>/
└── future/
    └── <model>/<realization>/<scenario>/<var>/<window>/<resolution>/
```

Notes:

- mirrors the curated `baseline/future` structure, including model,
  realization/member/statistic, scenario, window, and resolution for future
  products
- each 3D NetCDF file becomes one NetCDF file per pelagic zone
- the runner submits one job per main subtree:
  - `baseline/<var>`
  - `future/<model>`
- within each submitted job, the tool still parallelizes over files
- `OVERWRITE=no` by default skips existing pelagic products; set
  `OVERWRITE=yes` to refresh them
- current zones are:
  - `epipelagic` for `[0,200)`
  - `mesopelagic` for `[200,1000)`
  - `bathypelagic` for `[1000,4000)`
  - `abyssopelagic` for `[4000,6000)`
- the same weighting and single-level fallback rules used for fine layers also
  apply here
- the current tool uses file-level parallelism and is configured to use `5`
  CPUs per Slurm task
- output filenames follow patterns such as:
  - `global_ocean_biogeochemistry_hindcast_chl_clim_2006-2014_zone_epipelagic_0000_0200m.nc`
  - `b.e11.BRCP85C5CNBDRD.f09_g16.001.pop.h.TEMP.200601-210012.1deg_on_glorys_downscaled_thetao_2050-2060_zone_bathypelagic_1000_4000m.nc`

Method note:

- the same vertical-weighting assumption used for fine depth layers applies
  here as well
- pelagic-zone means therefore depend on either explicit vertical bounds or
  reconstructed bounds from the shared depth-center coordinate

### Curated Parquet trees

Built with:

- [export_ocean_downscaling_products_to_parquet.sh](../scripts/tools/export_ocean_downscaling_products_to_parquet.sh)
- [run_export_ocean_downscaling_products_layers_to_parquet.sh](../scripts/runners/products/run_export_ocean_downscaling_products_layers_to_parquet.sh)
- [run_export_ocean_downscaling_products_pelagic_to_parquet.sh](../scripts/runners/products/run_export_ocean_downscaling_products_pelagic_to_parquet.sh)
- [run_export_ocean_downscaling_products_depths_to_parquet.sh](../scripts/runners/products/run_export_ocean_downscaling_products_depths_to_parquet.sh)

Expected output roots:

```text
/home/SB5/ocean_downscaling_products_layers_parquet/
/home/SB5/ocean_downscaling_products_pelagic_parquet/
/home/SB5/ocean_downscaling_products_bydepth_parquet/
/home/SB5/ocean_downscaling_products_depths_parquet/
```

Notes:

- mirrors the fine-layer, pelagic, or individual-depth NetCDF tree
- exports each 2D NetCDF file to one Parquet table
- the runners submit one job per main subtree:
  - `baseline/<var>`
  - `future/<model>`
- layer and pelagic runners additionally split ensemble statistics by default
  (`SPLIT_ENSEMBLE_STATS=yes`); scenario splitting is optional
  (`SPLIT_FUTURE_SCENARIOS=no` by default)
- within each submitted job, the tool parallelizes over files and is
  configured to use `5` CPUs per Slurm task
- `OVERWRITE=no` by default skips existing Parquet products; set
  `OVERWRITE=yes` to refresh them
- the individual-depth Parquet runner mirrors the split-depth root selection:
  empty or `all` `MAX_DEPTH_M` reads `/home/SB5/ocean_downscaling_products_bydepth`
  and writes `/home/SB5/ocean_downscaling_products_bydepth_parquet`; a bounded
  value such as `MAX_DEPTH_M=600` reads `/home/SB5/ocean_downscaling_products_depths`
  and writes `/home/SB5/ocean_downscaling_products_depths_parquet`
- Parquet columns are:
  - `x`
  - `y`
  - `depth`
  - `<variable>_<units>`
- for fine-layer and pelagic exports, `depth` is a layer or zone label; for
  individual-depth exports, `depth` is the numeric depth in meters
- this remains the current tabular final delivery export

### Curated layer and pelagic GeoTIFF trees

Built with:

- [export_ocean_downscaling_products_to_geotiff.sh](../scripts/tools/export_ocean_downscaling_products_to_geotiff.sh)
- [run_export_ocean_downscaling_products_layers_to_geotiff.sh](../scripts/runners/products/run_export_ocean_downscaling_products_layers_to_geotiff.sh)
- [run_export_ocean_downscaling_products_pelagic_to_geotiff.sh](../scripts/runners/products/run_export_ocean_downscaling_products_pelagic_to_geotiff.sh)

Expected output roots:

```text
/home/SB5/ocean_downscaling_products_layers_geotiff/
/home/SB5/ocean_downscaling_products_pelagic_geotiff/
```

Notes:

- mirrors the fine-layer or pelagic NetCDF tree
- exports each 2D NetCDF file to one compressed GeoTIFF
- encodes floating-point values as integer rasters with:
  `stored_value = round(real_value * scale_factor)`
- downstream apps recover real values with:
  `real_value = stored_value / scale_factor`
- default scale factors are variable-aware:
  - `thetao`, `TEMP`, `so`, `SALT`, `uo`, `UVEL`, `vo`, `current_speed`: `100`
  - `o2`, `O2`: `1000`
  - `chl`, `CHL`: `10000`
- `ENCODE_DTYPE=auto` writes `Int16` when encoded values fit safely and
  promotes to `Int32` otherwise
- each export job writes a `geotiff_manifest.csv` containing source path,
  GeoTIFF path, variable, units, scale factor, encoded dtype, nodata value,
  real min/max, encoded min/max, compression, and CRS
- GeoTIFF export expects regular 1D `lon/lat`, `longitude/latitude`, or `x/y`
  coordinates; curvilinear inputs should be remapped before this delivery step

### Shiny-viewer sample GeoTIFF staging tree

Built with:

- [stage_ocean_downscaling_sample_products.sh](../scripts/tools/stage_ocean_downscaling_sample_products.sh)
- [run_stage_ocean_downscaling_sample_products.sh](../scripts/runners/products/run_stage_ocean_downscaling_sample_products.sh)

Expected output root:

```text
/home/SB5/ocean_downscaling_sample_products_geotiff/
├── layers/
│   ├── baseline/<var>/0p05/*.tif
│   └── future/<model>/<realization_or_statistic>/<scenario>/<var>/<window>/0p05/*.tif
├── pelagic/
│   ├── baseline/<var>/0p05/*.tif
│   └── future/<model>/<realization_or_statistic>/<scenario>/<var>/<window>/0p05/*.tif
├── depths/
│   ├── baseline/<var>/0p05/*.tif
│   └── future/<model>/<realization_or_statistic>/<scenario>/<var>/<window>/0p05/*.tif
└── manifests/
    ├── layers_geotiff_manifest.csv
    ├── pelagic_geotiff_manifest.csv
    ├── depths_geotiff_manifest.csv
    └── geotiff_manifest.csv
```

Notes:

- this is a copy-only staging step for viewer deployment tests
- it reads from the layer, pelagic, and individual-depth GeoTIFF trees
- it only stages `0p05` products
- it stages raster products only; `*.provenance.json` sidecars are kept as
  reproducibility metadata and are not copied into the viewer/sample tree
- baseline outputs keep the simple `baseline/<variable>/<resolution>` layout;
  manifests mark these rows as `model=baseline`, `realization=baseline`, and
  `scenario=baseline` for the Shiny app
- future outputs preserve model and realization/statistic in the staged path so
  the Shiny app can expose a `Model` selector:
  `future/<model>/<realization_or_statistic>/<scenario>/<variable>/<window>/<resolution>`
- ensemble products are staged as `future/ensemble/model_mean/...` and
  `future/ensemble/model_sd/...`
- when a non-ensemble future model/scenario/variable/window has multiple
  realizations, it keeps the first sorted realization only
- obsolete CESM/RCP-era future products are skipped by default with
  `EXCLUDE_FUTURE_MODELS="cesm_f09_g16 legacy_downscaled_rcp85"` and
  `EXCLUDE_FUTURE_SCENARIOS="rcp85"`
- it stages filtered manifests for the copied GeoTIFFs:
  - `layers_geotiff_manifest.csv`
  - `pelagic_geotiff_manifest.csv`
  - `depths_geotiff_manifest.csv`
  - `geotiff_manifest.csv`
- manifests preserve GeoTIFF scale/decode metadata so the Shiny app can recover
  physical values from integer rasters
- dry run is the default; use `DRY_RUN=no` to copy files

Typical commands:

```bash
./scripts/runners/products/run_stage_ocean_downscaling_sample_products.sh
DRY_RUN=no ./scripts/runners/products/run_stage_ocean_downscaling_sample_products.sh
```

The individual-depth source can be disabled with `STAGE_DEPTHS=no`, but the
default is now to stage it from:

```text
/home/SB5/ocean_downscaling_products_depths_geotiff
```

### Shiny-viewer sample COG staging tree

Built with:

- [create_cog_sample_products.sh](../scripts/tools/create_cog_sample_products.sh)
- [run_create_cog_sample_products.sh](../scripts/runners/products/run_create_cog_sample_products.sh)

Expected output root:

```text
/home/SB5/ocean_downscaling_sample_products_cog/
├── depths/
├── layers/
└── manifests/
```

Notes:

- this creates a parallel Cloud Optimized GeoTIFF tree for S3/tiler
  performance testing
- it reads from the staged GeoTIFF sample tree:
  `/home/SB5/ocean_downscaling_sample_products_geotiff`
- it mirrors only `layers/` and `depths/`; pelagic remains excluded
- every source GeoTIFF is converted to the same relative path under the COG
  root without decoding integer-scaled scientific values to float
- the tool prefers the GDAL `COG` driver, uses internal tiling, writes internal
  overviews, and preserves CRS, transform, nodata, datatype, compression, and
  GeoTIFF metadata tags
- manifests are copied/updated under `manifests/`, keep the staged GeoTIFF
  fields, point staged paths at the COG tree, and add `storage_format=cog`
- full-tree validation checks the top-level tree shape, manifest row counts,
  excluded legacy/pelagic paths, ensemble `chl` depth bounds, a known `chl`
  decoded max example, `gdalinfo`, `gdalinfo --json`, and `rio cogeo validate`
  when `rio` is available

Typical commands:

```bash
./scripts/runners/products/run_create_cog_sample_products.sh
DRY_RUN=no ./scripts/runners/products/run_create_cog_sample_products.sh
```

The default runner submits conversion jobs by subtree and then a dependent
manifest/full-tree validation job. To run everything in one Slurm job:

```bash
SUBMIT_MODE=single DRY_RUN=no ./scripts/runners/products/run_create_cog_sample_products.sh
```

### Curated by-depth NetCDF and GeoTIFF trees

Built with:

- [split_ocean_downscaling_products_by_depth.sh](../scripts/tools/split_ocean_downscaling_products_by_depth.sh)
- [run_split_ocean_downscaling_products_by_depth.sh](../scripts/runners/products/run_split_ocean_downscaling_products_by_depth.sh)

Default all-depth NetCDF output root:

```text
/home/SB5/ocean_downscaling_products_bydepth/
├── baseline/
└── future/
```

Shallow individual-depth roots for species workflows:

```text
/home/SB5/ocean_downscaling_products_depths/
/home/SB5/ocean_downscaling_products_depths_geotiff/
```

Notes:

- mirrors the curated `baseline/future` structure
- each 3D NetCDF file becomes one 2D NetCDF file per depth layer
- `VARS`, `INCLUDE_BASELINE`, and `INCLUDE_FUTURE` can restrict a run to the
  required variables and scopes
- `MAX_DEPTH_M` can limit exported depth centers:
  - empty or `all` exports all depths
  - `600` exports only depth centers `<= 600 m`
- when `MAX_DEPTH_M` is set and `OUT_ROOT` is not, the runner writes NetCDFs to
  `/home/SB5/ocean_downscaling_products_depths`
- set `GEOTIFF=yes` or `GEOTIFF=true` to submit a dependent GeoTIFF export job
  after the NetCDF split succeeds
- the default GeoTIFF root is `${OUT_ROOT}_geotiff`, so the 600 m default is:
  `/home/SB5/ocean_downscaling_products_depths_geotiff`
- the current tool uses file-level parallelism and is configured to use `6`
  CPUs per Slurm task
- depth is encoded in the filename with a zero-padded safe token such as:
  - `depth_0000p494m`
  - `depth_0005p079m`
  - `depth_0453p938m`
  - `depth_5727p917m`
- depth tokens use `MIN_DECIMALS=3` by default; if two selected depth centers
  round to the same filename token, the splitter stops with an error and asks
  for a higher `MIN_DECIMALS` value

Typical commands:

```bash
# Original behavior: all depths to /home/SB5/ocean_downscaling_products_bydepth
bash scripts/runners/products/run_split_ocean_downscaling_products_by_depth.sh

# Species workflow: original depth slices through 600 m plus matching GeoTIFFs
MAX_DEPTH_M=600 \
GEOTIFF=yes \
bash scripts/runners/products/run_split_ocean_downscaling_products_by_depth.sh

# Future ensemble current-speed NetCDFs at every original depth
VARS=current_speed \
FUTURE_MODELS=ensemble \
INCLUDE_BASELINE=no \
INCLUDE_FUTURE=yes \
bash scripts/runners/products/run_split_ocean_downscaling_products_by_depth.sh

# Export the matching shallow individual-depth NetCDF tree to Parquet
MAX_DEPTH_M=600 \
bash scripts/runners/products/run_export_ocean_downscaling_products_depths_to_parquet.sh
```

### Curated by-depth CSV tree

Built with:

- [export_ocean_downscaling_products_bydepth_to_csv.sh](../scripts/tools/export_ocean_downscaling_products_bydepth_to_csv.sh)
- [run_export_ocean_downscaling_products_bydepth_to_csv.sh](../scripts/runners/products/run_export_ocean_downscaling_products_bydepth_to_csv.sh)

Expected output root:

```text
/home/SB5/ocean_downscaling_products_bydepth_txt/
├── baseline/
└── future/
```

Notes:

- mirrors the by-depth NetCDF tree
- exports each by-depth NetCDF file to one CSV
- the current tool uses file-level parallelism and is configured to use `6`
  CPUs per Slurm task
- CSV columns are:
  - `x`
  - `y`
  - `depth`
  - `<variable>_<units>`
- singleton dimensions such as `time=1` are squeezed before export
- this workflow remains available for downstream tabular export of
  individual-depth slices, but it is not the current active derived-product
  path

## Download And Utility Scripts

Located in [scripts/bash](../scripts/bash):

- `download_GLORYS_parallel.sh`
- `bgc_monthly_download.slurm.sh`
- `process_esgf_wget_scripts.sh`

Archived CESM-LE download helpers are preserved under
[legacy/deprecated/scripts/bash](../legacy/deprecated/scripts/bash).

These are for acquisition, staging, and utilities. They are not the main
scientific processing workers.

## Example Output Patterns

### Monthly preparation outputs

Examples:

- hindcast:
  `global_ocean_biogeochemistry_hindcast_chl_200601.monmean.grid_0p25_global.nc`
- IPCC/ESGF:
  `chl_Omon_CNRM-ESM2-1_historical_r1i1p1f2_gn_200001-201412.grid_1deg_global.nc`

### Vertical interpolation outputs

Examples:

- hindcast:
  `<monthly_file>_on_glorys.nc`
- IPCC/ESGF:
  `<timeseries_file>_on_glorys.nc`

### Climatology outputs

Examples:

- monthly-files climatology:
  `global_ocean_biogeochemistry_hindcast_chl_clim_2006-2014.nc`
- time-series climatology:
  `ipcc_esgf_CNRM-ESM2-1_historical_r1i1p1f2_chl_clim_2006-2014.nc`
  `ipcc_esgf_CNRM-ESM2-1_ssp585_r1i1p1f2_chl_clim_2030-2040.nc`
  `ipcc_esgf_CNRM-ESM2-1_ssp585_r1i1p1f2_chl_clim_2050-2060.nc`
  `ipcc_esgf_CNRM-ESM2-1_ssp585_r1i1p1f2_chl_clim_2090-2100.nc`

### Delta outputs

Examples:

- raw delta:
  `ipcc_esgf_CNRM-ESM2-1_ssp585_r1i1p1f2_chl_delta_2050-2060_minus_2006-2014.nc`
- regridded delta:
  `ipcc_esgf_CNRM-ESM2-1_ssp585_r1i1p1f2_chl_delta_2050-2060_minus_2006-2014_grid_0p25_global.nc`

### Downscaled outputs

Examples:

- native `0.05` downscaled output:
  `ipcc_esgf_CNRM-ESM2-1_ssp585_r1i1p1f2_to_hindcast_chl_downscaled_2050-2060_grid_0p05_global.nc`
- regridded `0.25` downscaled output:
  `ipcc_esgf_CNRM-ESM2-1_ssp585_r1i1p1f2_to_hindcast_chl_downscaled_2050-2060_grid_0p25_global.nc`
- current final downscaled path:
  `/home/SB5/downscaled/CNRM-ESM2-1/r1i1p1f2/ssp585/chl/0p05/2050-2060/`
- additional current future windows include:
  `/home/SB5/downscaled/CNRM-ESM2-1/r1i1p1f2/ssp585/chl/0p05/2030-2040/`
  and `/home/SB5/downscaled/CNRM-ESM2-1/r1i1p1f2/ssp585/chl/0p05/2090-2100/`
- retained CESM final downscaled path:
  `/home/SB5/downscaled/cesm_f09_g16/001/rcp85/thetao/0p05/2050-2060/`

## Expected Cluster Paths

Common paths used in the current workflows include:

- `/home/sandbox-sparc/cesmle-ocn-fetch`
- `/home/SB5/reanalysis/glorys12v1/downloads`
- `/home/SB5/reanalysis/glorys12v1/monthly_0p05`
- `/home/SB5/reanalysis/global_ocean_biogeochemistry_hindcast/downloads`
- `/home/SB5/reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p25`
- `/home/SB5/reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p05`
- `/home/SB5/reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p05_glorys_coast`
- `/home/SB5/ipcc_esgf/downloads`
- `/home/SB5/ipcc_esgf/monthly_1deg`
- `/home/SB5/ipcc_esgf/cmip5_rcp85`
- `/home/SB5/downscaled`
- `/home/SB5/downscaled_rcp85` (legacy CESM physical downscaled root)
- `/home/SB5/ocean_downscaling_products`
- `/home/SB5/ocean_downscaling_products_layers`
- `/home/SB5/ocean_downscaling_products_pelagic`
- `/home/SB5/ocean_downscaling_products_depths`
- `/home/SB5/tmp`

Because these are embedded in scripts and runners, moving the workflow to a new
system requires path updates.

## Software Assumptions

Dependencies depend on the selected stage; Python is used by active workers,
not only the standalone test files. Provide:

- Bash 4+ and standard Unix tools; Slurm `sbatch`, `squeue`, and `sacct` for
  submission and predecessor verification.
- CDO with compatible NetCDF support; check worker paths because some use
  `/usr/bin/cdo` explicitly. NCO tools such as `ncks` and `ncatted` are used by
  relevant processing/metadata branches.
- Python 3 with NumPy, xarray, and NetCDF support (`netCDF4`/`cftime`) for active
  numerical and validation branches. SciPy is required for the final complete
  coastal-fill fallback when enabled.
- Rscript and `jsonlite` for ESGF discovery; `wget` and checksum utilities for
  fetching, and `curl` for workflows that use it.
- pandas/PyArrow for Parquet exports; the GDAL/rasterio tooling used by the
  selected GeoTIFF/COG path, including COG support where requested.
- `ncgen` for local regression fixtures and Git for repository provenance.

These are stage requirements, not a pinned production environment. Record actual
software versions with each release and verify the selected branches on the
production toolchain before a full run.

## Methodological Assumptions

The current downscaling workflow makes several explicit methodological
assumptions that should be kept in mind when interpreting the outputs.

- Future conditions are treated as scenario-conditioned climate projections, not
  predictions or forecasts. The products are intended for climatological
  exposure and ecological screening workflows, not event timing or weather-like
  forecasting.

- This repository produces downscaled climatological projection products from
  CMIP/IPCC monthly ocean fields. It does not generate daily dynamically
  consistent 3D ocean forecasts or simulations; those would require running a
  regional ocean model such as ROMS with appropriate forcing and boundary
  conditions.

- Future change is represented with a climatological change field computed
  within each model family, then transferred onto a trusted target baseline.
  Most variables use an additive delta:
  `downscaled projection = trusted target baseline + model-derived change field`.
  The current IPCC/ESGF `chl` path uses a log-ratio delta:
  `downscaled projection = trusted target baseline * exp(model-derived log change)`.
  For `chl`, the log-ratio delta step applies a tiny positive floor and retains
  the established no-change handling for finite invalid/floored inputs. It also
  masks multiplicative factors outside the inclusive range `0.01–100`. These
  rejected cells remain missing through downscaling so they cannot contribute a
  baseline/no-change value to the ensemble. The ensemble output includes a
  `model_count` product recording the number of valid contributing models at
  every cell.

- The central delta-change assumption is that each model's simulated
  climatological change signal is transferable onto the trusted baseline grid,
  coastline, vertical levels, and present-day climatology. This preserves the
  trusted baseline state while borrowing the model's projected change signal.

- The hindcast climatology is treated as the historical baseline for the
  IPCC-to-hindcast downscaling branch.

- Vertical matching to the GLORYS reference grid is performed before the
  climatology and delta steps for branches where comparable vertical structure
  is required.

- For current IPCC/ESGF biogeochemistry downscaling, the target horizontal
  domain is the GLORYS `0.05` grid plus the GLORYS wet mask. GLORYS supplies
  the grid and coastline mask, not the biogeochemical values.

- The hindcast biogeochemistry baseline is first rebuilt from the `0.25`
  hindcast climatology tree into a complete `0.05` GLORYS-coast-filled
  baseline product. Future anomaly fields are then remapped and repaired
  against the same GLORYS wet mask plus any cells already valid in that fixed
  baseline before being added to it.

- Baseline completion and anomaly completion use different fallback meanings.
  Remaining GLORYS-wet baseline gaps are completed by local propagation from
  finite biogeochemistry baseline values, then by the nearest finite baseline
  donor if a GLORYS-wet cell is disconnected from local donors. Remaining
  anomaly gaps can use a zero anomaly fallback only after local propagation
  fails, which means carrying the fixed baseline forward unchanged.

- The current default coastal-fill method is distance-weighted interpolation.
  During a fill pass, donor values come from the original finite source field;
  newly filled cells are not reused as donors for other missing cells in that
  same pass.

- For current IPCC/ESGF biogeochemistry, the anomaly fill then requires
  complete coverage inside the allowed GLORYS-plus-baseline domain. Any anomaly
  cells still missing after the bounded distance-weighted pass are filled by
  local propagation from neighboring repaired anomaly cells. This is an
  explicit coverage assumption so future products share the same coastal domain
  as the fixed hindcast baseline.

- If no connected anomaly donor exists even after local propagation, the
  current IPCC/ESGF biogeochemistry path assigns a zero anomaly. This carries
  the fixed hindcast baseline forward unchanged at those cells.

- The final absolute future field is not horizontally filled after addition.
  The two repaired inputs are the GLORYS-coast baseline product and the
  remapped anomaly product.

- The coastal-fill implementation is target-mask-based, not a guarantee that
  coarse climate-model projections resolve fine coastal gradients. Its purpose
  here is to make the hindcast baseline and future anomaly fields share the
  same GLORYS-coast ocean domain before final addition.

- The force-complete baseline/anomaly fallback is not conservative remapping. It
  is a pragmatic choice for coastal biological delivery products where
  consistent wet-mask coverage is more important than preserving tiny
  unresolved anomaly holes from coarse IPCC/ESGF source fields. The zero-anomaly
  fallback should be treated as a caveat in any interpretation of fine coastal
  anomaly patterns.

- Horizontal remapping method is not assumed to be universal across all model
  products:
  curvilinear or unstructured native grids may require `remapdis`, while
  regular lon/lat grids may still be handled with `remapbil`.

- Regridding choices are treated as workflow assumptions, not purely technical
  details, because they can introduce or remove visible artifacts such as seams.

- Missing top layers are handled pragmatically in the final downscaled product:
  after baseline plus anomaly is computed, any missing top layer or layers are
  filled from the first deeper level that contains valid values in that same
  output column.

- Baseline climatologies built from monthly files can also apply the same
  top-gap fill logic after climatology generation. This allows baseline
  products such as hindcast biogeochemistry climatologies to stabilize missing
  shallow layers without changing the upstream monthly/intermediate files.

- The top-layer fill is intended to stabilize shallow output structure where the
  source products do not provide complete surface information. It is therefore a
  methodological choice, not just a file-repair step.

- Mask consistency across baseline, climatology, delta, and downscaled products
  matters. Older or stale files with outdated naming conventions can produce
  misleading results if later runners pick them up by wildcard.

- This workflow is a statistical downscaling approach built from climatologies,
  anomalies, interpolation, and remapping. It is not a dynamical ocean-model
  simulation, and it should not be interpreted as adding resolved fine-scale
  coastal dynamics to the source climate projections.

## Next Steps For Future Statistical Improvements

The most useful future additions would be small validation and sensitivity
checks around the current change-field method, not a full empirical-statistical
downscaling framework.

- Validation first: add a historical pseudo-future test. For example, use an
  earlier model window to project a later observed, hindcast, or GLORYS window,
  then compare the projected field against the trusted target. Useful metrics
  include bias, RMSE/MAE, spatial correlation, and possibly quantile error,
  summarized by variable, depth, region, and coast/offshore class. This would
  show where the current method is already good enough and where the caveats
  matter most.

- Variable-specific delta modes: keep additive deltas for `thetao`, probably
  `so`, and velocities depending on interpretation. The current IPCC/ESGF `chl`
  path uses a log-ratio delta:

  ```text
  downscaled = baseline * future_model / historical_model
  log(downscaled) = log(baseline) + [log(future_model) - log(historical_model)]
  ```

  Similar sensitivity checks may be useful for bounded or strictly positive
  variables such as `o2`, `ph`, and `siconc` before considering heavier
  empirical-statistical downscaling methods.

- Distribution check, not full quantile mapping: full daily or monthly quantile
  mapping is probably unnecessary if temporal structure is not needed. A simpler
  check can compare baseline and future distributions by depth or region and
  flag cases where additive deltas create strange values, compressed
  variability, or negative `chl`/`o2`.

## Important Current Distinctions

To avoid confusion:

- `temporal_aggregate_regrid.slurm.sh` is **not** a climatology script.
  It prepares monthly data and harmonizes grids.

- when `temporal_aggregate_regrid.slurm.sh` runs with `METHOD=auto`, it chooses
  the remap operator from the source `gridtype` metadata, not from the ESGF
  filename label alone.

- `climatology_window_from_monthly_files.slurm.sh` and
  `climatology_window_from_timeseries.slurm.sh` **are** climatology scripts.
  They compute period means from monthly data.

- `vertical_interpolate_to_reference.slurm.sh` is the step that creates
  `on_glorys/` outputs before vertically matched climatologies are computed.

- `delta_from_climatologies.slurm.sh` computes model-derived change-field
  products; it does not add them to a baseline.

- `add_anomaly_to_baseline_with_coastal_fill.slurm.sh` is the production final
  addition/downscaling worker; the older non-coastal worker is deprecated.
  It combines a baseline climatology with an anomaly/delta field. In the
  current IPCC/ESGF biogeochemistry path, the coastal-fill variant reads the
  GLORYS-coast-filled hindcast baseline and repairs missing remapped anomaly
  cells inside the GLORYS wet mask plus any baseline-valid cells before
  addition. That branch now requires complete anomaly coverage inside that
  allowed domain, using local propagation for any cells still missing after the
  bounded donor search.

- The downscaling part of the overall workflow still continues after
  climatologies. Climatologies are not the final product; they are the inputs to
  later anomaly, delta, and downscaling stages.

- Final downscaled future products now use
  `/home/SB5/downscaled/<model>/<realization>/<scenario>/<var>/...`.
  For the current CMIP6/IPCC workflow this can include the five selected
  models, first available members, `ssp126`, `ssp245`, and `ssp585`, and the
  expanded future variables. For example:
  `/home/SB5/downscaled/CNRM-ESM2-1/r1i1p1f2/ssp585/chl/...`.
  CESM physical products use the same final provenance order, for example:
  `/home/SB5/downscaled/cesm_f09_g16/001/rcp85/thetao/...`. The older
  `/home/SB5/downscaled_rcp85` root remains a legacy fallback for physical
  products during transition.

- IPCC/ESGF filenames still carry model, scenario, and member provenance, and
  the final downscaled tree also exposes the realization/member as a directory
  level so multiple models, members, and scenarios can coexist cleanly.

- 3D CMIP6/IPCC variables go through `parts/`, `on_glorys/`,
  `clim_windows/`, and `delta_windows/`. 2D variables such as `zos`, `mlotst`,
  and `siconc` skip `on_glorys/` and compute climatologies directly from
  `parts/`.

- `siconc` is included in both the GLORYS baseline and future/product side of
  the workflow. `zooc` is included in the future/product side only until a
  trusted baseline is configured.
