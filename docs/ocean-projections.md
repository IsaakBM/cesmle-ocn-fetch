# Ocean projections · Sources and interpretation

[Project overview](../README.md) · [Fields and units](#from-source-to-result) · [Time and model spread](#monthly-and-seasonal-product-design) · [Access and rights](#data-availability-citation-and-rights) · [Code guide](../scripts/README.md)

The [inventory](../data/manifests/paper_products.csv) describes 11 planned
fields and one diagnostic. [Trace a salinity record](#trace-one-field-from-the-catalogue)
without downloading ocean data, or [check what the proposed viewer would show](#what-the-viewer-can-show).

## Interpret a projection

**At a green turtle feeding site, would the water warm more near the surface
or at feeding depth in December–February?** This example illustrates how
to design a comparison. It uses no turtle observations or measured trends.
The projected grids still await scientific validation.

1. **Match the habitat.** Use independent observations to establish the
   location, season and feeding depth. A surface sighting alone cannot
   establish feeding depth. For potential temperature (`thetao`, °C), record the shallowest
   wet level and the depth centre closest to the observed feeding depth.
   Check that the two levels are distinct and both lie in water at the site.
2. **Compare warming at each depth.** Under SSP2-4.5, subtract the 2006–2014
   December–February average from the 2050–2060 average at **each** level.
   Compare those two changes for the same model and member. Comparing the
   two future temperatures alone would also include the historical
   temperature difference between depths.
3. **Check local support.** The method assumes the model’s change applies
   to the local baseline. Two neighbouring 0.05° cells may differ because
   their baselines differ even if the model projects the same warming in
   both. Check the water mask and coastal filling at both depths. If either
   level lacks a valid value, omit that pair and report the gap. Treating
   a missing change as zero would imply no warming or cooling.
4. **Check agreement.** Compare the changes for models present at both
   depths. Read the [model count and spread](#monthly-and-seasonal-product-design)
   at each level. Even equal counts can hide different contributors.
   Report which models agree on the direction of the contrast and which
   disagree. The spread measures differences among these models. It cannot
   tell you the probability of a particular outcome.

Such a comparison could help prioritise sites for temperature monitoring.
Seasonal averages cannot predict the timing of a heatwave or establish how
turtles will respond. See the [method assumptions](pipeline_reference.md#methodological-assumptions)
and [checks required before release](pipeline_validation_and_release.md).

## Trace one field from the catalogue

Suppose you need **sea water salinity** (`so`) at a GLORYS depth for
**2050–2060 under SSP2-4.5**. For IPSL-CM6A-LR, the inventory selects member
`r1i1p1f1` on the model’s native grid (`gn`). You need both the historical
and scenario runs to estimate the change.

December–February (DJF) seasons take the year of January. DJF 2050 begins
in **December 2049** and DJF 2006 begins in **December 2005**. Including both
whole-window and DJF means requires these [CMIP6 catalogue records](../data/manifests/ipcc_esgf_nci_cmip6_ocean_plus_siconc_wget_manifest.csv).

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
   [calculate the change](../scripts/core/delta_from_climatologies.slurm.sh)
   by subtracting the 2006–2014 salinity climatology from the 2050–2060
   climatology. For a DJF projection, use DJF in both windows.
2. Remap the change to the 0.05° grid and [add it to the matching GLORYS12v1 baseline](../scripts/runners/ipcc_esgf_to_hindcast/run_add_anomaly_to_baseline_with_coastal_fill.sh)
   for 2006–2014. The baseline dataset is `cmems_mod_glo_phy_my_0.083deg_P1D-m`.
3. Check the salinity convention in both sources. The inventory treats
   `0.001` and `1e-3` as equivalent unit labels. The workflow clips
   negative salinity to zero. Inspect wet cells near the coast for filling and
   clipping, and keep missing values distinct from genuine zeros.

## From source to result

The proposed global products use a regular
[0.05° grid](../scripts/runners/glorys/run_temporal_aggregate_regrid.sh)
with 7,200 longitudes and 3,601 latitudes. Ocean coverage varies with
depth and the wet mask. The [source selection guide](../data/manifests/README.md)
explains the inventory columns, inputs and open questions.

| Field and intended output units | Spatial support and interpretation |
| --- | --- |
| Potential temperature `thetao` (°C), salinity `so` (0.001), currents `uo` and `vo` (m s⁻¹) | [GLORYS](../scripts/runners/glorys/) depth levels at 0.05°. Keep the signed velocity components and check grid orientation. |
| Sea surface height `zos` (m), mixed-layer thickness `mlotst` (m), sea ice fraction `siconc` (0–1) | Two-dimensional fields at 0.05°. Convert ice changes from percentage points to fractions before addition. |
| Dissolved oxygen `o2` (mmol m⁻³), chlorophyll `chl` (mg m⁻³), `ph` (dimensionless) | [Biogeochemical hindcast](../scripts/runners/global_ocean_biogeochemistry_hindcast/) with [coastal transfer](../scripts/runners/ipcc_esgf_to_hindcast/). Proposed grids are 0.05° and 0.25°. Only the oxygen pilot pairs model history with change for the required correction. Chlorophyll conversion, log-ratio exclusions and the pH convention need review. |
| Current speed `current_speed` (m s⁻¹) | [Derive speed per member](../scripts/tools/derive_current_speed_products.sh) from aligned components at 0.05° before ensemble statistics. The current method covers full periods only. Speed from mean components differs from the mean of monthly speeds. |
| Zooplankton carbon `zooc` (mol m⁻³) | Diagnostic change only at 1°. No trusted baseline has been selected for downscaling. |

The proposed [delivery formats](../scripts/runners/products/) are NetCDF,
GeoTIFF and Parquet. Individual depth centres through 600 m differ from
historical layer averages.

### What the viewer can show

The planned Shiny viewer would display **whole-period averages at 0.05°**
from cloud-optimised GeoTIFFs (COGs). This checkout includes the
[sample preparation code](../scripts/tools/stage_ocean_downscaling_sample_products.sh)
and [COG conversion code](../scripts/tools/create_cog_sample_products.sh).
It provides no confirmed public viewer address.

The [viewer selection](ocean_pipeline.md#what-the-workflow-checks) excludes
seasonal fields and model counts. The turtle comparison would need the
seasonal NetCDF fields for individual models and the corresponding
ensemble statistics. A whole-period map cannot answer that question.

## Monthly and seasonal product design

The [Coupled Model Intercomparison Project Phase 6 (CMIP6) workflow](../scripts/runners/ipcc_esgf/) covers `ssp126`, `ssp245`
and `ssp585` for 2030–2040, 2050–2060 and 2090–2100. For fields with subannual products, compare the same
calendar month, complete season or whole window with 2006–2014.
[Period definitions](pipeline_reference.md#monthly-and-seasonal-product-design)
explain the December boundary. The seasonal calculation weights months by
their length in the source calendar, then weights complete season years equally.

The five configurations are CNRM-ESM2-1, IPSL-CM6A-LR, MPI-ESM1-2-HR,
MPI-ESM1-2-LR and UKESM1-0-LL. The two MPI configurations share a model
family. Read each [ensemble](../scripts/tools/build_ocean_downscaling_ensemble_products.sh)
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
[offline workflow](ocean_pipeline.md) to set `PAPER_NODE_TABLE` before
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
against their NetCDF sources. See the [validation and release procedure](pipeline_validation_and_release.md).

## Data availability, citation and rights

**Model inputs.** Use the [source selection guide](../data/manifests/README.md)
to find the CMIP6 model, experiment and member. The [ESGF file catalogue](../data/manifests/ipcc_esgf_nci_cmip6_ocean_plus_siconc_wget_manifest.csv)
lists filenames, download URLs and checksums. Replica URLs can change.

**Local baselines.** Consult the Copernicus Marine records for
[GLORYS12v1 physics](https://data.marine.copernicus.eu/product/GLOBAL_MULTIYEAR_PHY_001_030/description)
and the [Global Ocean Biogeochemistry Hindcast](https://data.marine.copernicus.eu/product/GLOBAL_MULTIYEAR_BGC_001_029/description).
Match the dataset identifier to `baseline_dataset` in the inventory.
The [GLORYS downloader](../scripts/bash/download_GLORYS_parallel.sh)
requires a Copernicus Marine login. Follow each provider’s access terms.

**Project grids.** Full inputs and derived grids are held on managed
storage outside this checkout. Access requires separate permission.
The [catalogue example](#trace-one-field-from-the-catalogue) is available
without that access. The [restricted rehearsal](#rehearse-a-paper-selection-offline)
uses synthetic tasks and cannot verify ocean values.

### How to cite this work

- **Code used today.** Record `IsaakBM/cesmle-ocn-fetch` and the full
  commit returned by `git rev-parse HEAD` in the checkout you used.
  Describe any local changes separately. The offline guide’s `v1.0.0`
  identifies the computing environment only.
- **Source data.** Use each provider’s recommended citation and credit
  the modelling groups and data producers named in those records. For the
  [salinity example](#trace-one-field-from-the-catalogue), record IPSL-CM6A-LR,
  `r1i1p1f1`, `gn`, `historical` (`v20180803`) and `ssp245` (`v20190119`).
  Cite GLORYS12v1 separately if you also used the baseline. A catalogue
  lookup alone does not establish use of the underlying data.
- **Paper and derived grids.** The data paper is in preparation. When
  available, use its published author list and citation for the methods.
  Citation is voluntary. For released grids, cite the archive record for
  the exact version analysed and report the variable, scenario, period,
  grid and depth used. No permanent data identifier is confirmed here.

### Credits and reuse

The [MIT licence](../LICENSE) covers the project's own code and associated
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
simulator. Codex also prepared the salinity schematic in the project overview. It uses an invented coastline and illustrative colours, with no measured or modelled values.
