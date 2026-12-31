# Seafloor conditions and the 2015–2025 window

Planning assessment, 29 December 2026 · Repository revision `2ac961f`

**Recommendation.** Start with monthly seafloor potential temperature (`tob`) for all five CMIP6 branches. Add 2015–2025 to the whole-period, monthly and seasonal calculations, keeping 2006–2014 as the common reference. Produce a separate contemporary estimate from GLORYS and the biogeochemistry hindcast so that we can evaluate the downscaled results.

This is a feasibility assessment. The file counts come from catalogue metadata and the local download manifest. No NetCDF files were downloaded or opened, no cluster holdings were verified and no production changes were made. The proposed methods and release criteria below still need testing.

## 1. Download budget and coverage

The two additions together would require **142 CMIP6 files, approximately 61.79 GB** beyond the current time-filtered selection, assuming those existing inputs are available. Check the cluster inventory before ordering any files.

| Addition | Unique files | Approximate raw size |
| --- | ---: | ---: |
| `tob` for the existing reference and three future windows | 70 | 5.16 GB |
| Extra `tob` chunks for 2015–2025 | 6 | 0.28 GB |
| Extra chunks for 2015–2025 across the existing 11 variables | 66 | 56.34 GB |
| **Combined, rounded after summing bytes** | **142** | **61.79 GB** |

All 76 `tob` files together amount to approximately 5.45 GB. These decimal GB estimates exclude Copernicus inputs, static grids, optional variables, working space, intermediates and delivery products. Estimate those separately after an inventory and a pilot run.

### CMIP6 selection

Keep the existing native grid label `gn`, monthly ocean table `Omon` and sea-ice table `SImon` for `siconc`. Pair each historical run with the same member under `ssp126`, `ssp245` and `ssp585`. The table counts historical files once and includes all four scenario windows.

| Model | Member | Historical `tob` files | `tob` files per SSP | Total `tob` | Extra files for existing variables | Direct `sob` coverage |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| CNRM-ESM2-1 | `r1i1p1f2` | 1 | 1 | 4 | 0 | Historical member missing |
| IPSL-CM6A-LR | `r1i1p1f1` | 1 | 1 | 4 | 0 | Complete |
| MPI-ESM1-2-HR | `r1i1p1f1` | 2 | 14 | 44 | 66 | Complete |
| MPI-ESM1-2-LR | `r1i1p1f1` | 2 | 5 | 17 | 0 | Complete |
| UKESM1-0-LL | `r1i1p1f2` | 1 | 2 | 7 | 0 | Complete |

The catalogue lists continuous monthly filename ranges for all 165 model × SSP × existing-variable combinations in 2015–2025. Most files selected for later periods already include those years. Only MPI-ESM1-2-HR needs both `201501-201912` and `202001-202412` for each SSP. Its `202501-202912` chunk is already selected for December 2029.

- The 66 files cover `thetao`, `so`, `uo`, `vo`, `zos`, `mlotst`, `siconc`, `chl`, `o2`, `ph` and `zooc`. The same two chunks for `tob` account for the additional six files above.
- Generate a separate candidate manifest for `tob`. Preserve the reviewed combined manifest until model, member, grid, version, checksum and time coverage have been reconciled. Deduplicate replicas and select entire files intersecting the required months.
- Check the raw and prepared inventories independently. A long file may be present even if its early months were omitted from processing. Compare recorded checksums with the catalogue, verify downloaded bytes and decode timestamps before accepting coverage.

### Copernicus inputs to inventory and fill

Both monthly catalogues list all 133 months from December 2014 through December 2025. Also verify December 2005 through December 2014 for historical seafloor climatologies. The [previous storage inventory](sb5_storage_migration_plan.md) records `bottomT` directories, but their contents still need checking.

| Source | Inputs to retain or obtain | Planned use |
| --- | --- | --- |
| [GLORYS12V1](https://data.marine.copernicus.eu/product/GLOBAL_MULTIYEAR_PHY_001_030/description) | `cmems_mod_glo_phy_my_0.083deg_P1D-m` for the current daily workflow. Check `bottomT`, `thetao`, `so`, `uo`, `vo`, `zos`, `mlotst` and `siconc` | Physics, sea ice and direct seafloor temperature |
| [Global Ocean Biogeochemistry Hindcast](https://data.marine.copernicus.eu/product/GLOBAL_MULTIYEAR_BGC_001_029/description) | `cmems_mod_glo_bgc_my_0.25deg_P1M-m` with `chl`, `o2` and `ph` | Contemporary biogeochemistry and candidate bottom fields |
| Static fields | Matching native bathymetry, wet masks, bottom-level indices and cell depths where available. Check CMIP6 `Ofx/deptho` against each source grid | Identify bottom cells and quantify differences in seafloor depth |

The GLORYS monthly product `cmems_mod_glo_phy_my_0.083deg_P1M-m` also includes `bottomT`. Compare a common period with our daily-to-monthly preparation before considering a switch. Record any changes in source version or averaging method across the two periods.

## 2. Seafloor product design

Publish a separate two-dimensional seafloor family alongside fixed-depth and pelagic products. Each value describes the water at the local model seabed. Its physical depth varies horizontally.

| Priority | Variable | Proposed source and calculation |
| --- | --- | --- |
| First release | Potential temperature | Use direct CMIP6 `tob` and GLORYS `bottomT`. Both describe sea-floor potential temperature in °C. |
| Next | Salinity | Derive consistently from native `so` for all five branches. Use direct `sob` to test extraction wherever available. Keep the selected CNRM member throughout. |
| Next | Dissolved oxygen and pH | Extract from native `o2` and `ph` in CMIP6 and the hindcast. Check units, pH scale and vertical coverage. No matching direct monthly bottom fields were identified. |
| Next | Current speed | Align `uo` and `vo` at a common wet location and depth, accounting for staggered grids. Compute speed at each monthly timestep before monthly and seasonal averaging. |
| Exploratory | Chlorophyll | Test near-bottom `chl` coverage and ecological relevance. Retain the existing log-ratio checks and invalid-cell mask. |
| Exploratory | Bottom pressure | Direct `pbo` spans all five branches and all periods. Assess the scientific use and identify a compatible baseline before downscaling. |

For each model, SSP, window and matching temporal summary, calculate

```text
bottom temperature change = CMIP6 tob(window) − CMIP6 tob(2006–2014)
downscaled bottom temperature = GLORYS bottomT(2006–2014) + remapped change
```

Use the existing 2D horizontal workflow, subject to a bathymetry check. Skip vertical interpolation. Remap the change to the 0.05° GLORYS target grid and apply the valid `bottomT` mask. Retain source and target depths for interpretation.

For derived fields, identify the deepest wet cell on each native grid **before horizontal remapping or vertical interpolation**. Use the grid mask or bottom index to distinguish a dry cell from a missing bottom measurement. Flag a missing or truncated profile instead of silently substituting a shallower value. Keep the sampled depth and its distance from the mapped seabed.

Test the extraction on `thetao` against `tob` and on `so` against `sob`. Compare native fields first, then assess remapping separately. Report bias, absolute error, valid area and depth mismatch across shelves, slopes and deep water. Review coastal filling and large depth discrepancies before extending the method to oxygen, pH or currents.

## 3. Contemporary conditions and seasonality

Keep two distinct 2015–2025 products.

1. **Contemporary reference.** Calculate conditions directly from GLORYS and the hindcast. Use these fields for recent ecological exposure estimates and as a comparison dataset. The hindcast is model-based and GLORYS assimilates observations.
2. **Scenario-conditioned estimates.** For each SSP and member, calculate 2015–2025 changes relative to its own 2006–2014 historical run. Apply them to the corresponding 2006–2014 trusted field. Keep the three SSPs separate. Using 2015–2025 as the anomaly-add baseline would compromise the comparison.

2015–2025 includes 11 calendar years, matching the three later windows. Retain one whole-period mean, 12 monthly climatologies and four seasonal climatologies for each applicable combination.

| Window | Whole-period and monthly inputs | Additional month for DJF | Source for model fields |
| --- | --- | --- | --- |
| 2006–2014 | Jan 2006–Dec 2014 | Dec 2005 | Historical |
| **2015–2025** | **Jan 2015–Dec 2025** | **Dec 2014** | **Historical December followed by the selected SSP** |
| 2030–2040 | Jan 2030–Dec 2040 | Dec 2029 | Same SSP |
| 2050–2060 | Jan 2050–Dec 2060 | Dec 2049 | Same SSP |
| 2090–2100 | Jan 2090–Dec 2100 | Dec 2089 | Same SSP |

For 2015–2025, use January 2015 through December 2025 for the 132 whole-period and monthly inputs. Seasonal calculations use December 2014 through November 2025. For DJF 2015, take exactly December 2014 from the matching historical run and January–February 2015 from each SSP. Verify member, parent metadata, grid, units and calendar across the join. Preserve both source paths.

Follow the [existing seasonal convention](../README.md#monthly-and-seasonal-product-design). Name DJF by its January year, weight months by calendar length within each season and average the 11 complete season-year means equally. Each season uses 33 monthly samples. December 2025 contributes to the whole-period and December means only. No 2026 input is required.

## 4. Pipeline changes to plan

| Stage and current entry points | Proposed changes |
| --- | --- |
| [CMIP6 discovery](../scripts/R/discover_ipcc_esgf_nci_cmip6.R) and [fetch](../scripts/R/fetch_ipcc_esgf_cmip6_manifest.R) | Register `tob` and the 2015–2025 SSP range. Preserve December 2014 in historical selection. Check explicit member pairs before merging manifests. Reconcile the dry-run file list with section 1. |
| [GLORYS download](../scripts/bash/download_GLORYS_parallel.sh) and [hindcast download](../scripts/bash/bgc_monthly_download.slurm.sh) | Replace the GLORYS 2021 interim-dataset branch and the skip for later years. Verify dataset IDs and filename filters against current listings. Raising `YEAR_END` alone skips 2022–2025. The hindcast downloader already defaults through 2025. |
| [GLORYS](../scripts/runners/glorys/) and [hindcast](../scripts/runners/global_ocean_biogeochemistry_hindcast/) preparation | Extend year selection and parameterize the fixed 2006–2014 climatology dates and expected counts. Include boundary Decembers. GLORYS already selects `bottomT`, but its climatology runner should also classify it as 2D. Prepare the contemporary hindcast on the corresponding GLORYS coastal mask. |
| [Model preparation and climatologies](../scripts/runners/ipcc_esgf/) | Register `tob` in default lists and 2D routing, read horizontal `parts/` and bypass vertical interpolation. Add the contemporary window to all three modes. For later derived bottom fields, add native extraction upstream of the 1° remap. |
| [Source audit](../scripts/tools/audit_climatology_source_coverage.py) and [time-series worker](../scripts/core/climatology_window_from_timeseries.slurm.sh) | Extend the audit to the new dates, both bottom names and the full requested stack including `zooc`. Pass the historical December separately to the seasonal worker, which currently discovers inputs within one experiment. Reject gaps, duplicate months and mixed members. |
| [Delta runner](../scripts/runners/ipcc_esgf/run_delta_from_climatologies.sh) and [anomaly addition](../scripts/runners/downscaling/run_add_anomaly_to_trusted_baseline_with_coastal_fill.sh) | Update future tags, monthly and seasonal window validation, templates and GLORYS routing. Map `tob` to `bottomT` explicitly. Test the internal NetCDF names as well as paths because the worker uses the target variable. Keep additive temperature changes, chlorophyll log ratios and the delta-only limit for `zooc`. |
| [Organization](../scripts/tools/organize_ocean_downscaling_products.sh), [speed](../scripts/tools/derive_current_speed_products.sh) and [ensembles](../scripts/tools/build_ocean_downscaling_ensemble_products.sh) | Separate contemporary reference, historical baseline and SSP outputs. Include window, temporal mode and month or season in product selection. The ensemble tool expects one file per model product. Derive monthly speed upstream of averaging. Preserve existing whole-period speed semantics and label the distinction. |
| [Delivery and audits](../scripts/runners/products/) | Propagate 2015–2025 through applicable fixed-depth, fine-layer, pelagic and export jobs. Route 2D bottom fields directly to dedicated outputs without depth binning. Check masks, units, time bounds, provenance and output uniqueness in every mode. |

## 5. Pilot and release checks

1. **Inventory first.** Confirm actual raw files, versions and decoded monthly coverage. Estimate Copernicus transfer and scratch space. Record what is missing before downloads.
2. **Pilot the difficult cases.** Use MPI-ESM1-2-HR under one SSP to exercise chunk boundaries and DJF 2015. Use CNRM-ESM2-1 to test member selection and the missing historical `sob`. Check the GLORYS temperature mapping on shelf, slope and deep-water cells.
3. **Check calculations.** Independently reconstruct a monthly change and DJF 2015, including calendar weights. Confirm 11 samples per calendar month, 11 complete years per season and no December leakage. Compare 2006–2014 and the three original windows with accepted outputs.
4. **Evaluate contemporary estimates.** Compare each downscaled SSP with the contemporary reference on a shared wet mask. Report area-weighted bias, mean absolute error, seasonal amplitude and peak timing where meaningful. Compare against carrying 2006–2014 forward unchanged. Interpret differences in light of internal variability and reference uncertainty.
5. **Expand after review.** For each SSP and temporal summary, retain the ensemble mean, sample standard deviation and valid-model count per cell. Document the related MPI configurations. Follow the [release procedure](pipeline_validation_and_release.md) before promoting outputs.

Decisions for the pilot include acceptable bathymetric mismatch, treatment of coastal gaps, the choice of daily or monthly GLORYS input and which derived seafloor variables warrant release. No numerical acceptance thresholds have been set.

## Evidence for repeating the catalogue check

The assessment compared `data/manifests/ipcc_esgf_nci_cmip6_ocean_plus_siconc_wget_manifest.csv` with [NCI ESGF file records](https://esgf.nci.org.au/esg-search/search?project=CMIP6&type=File&format=application%2Fsolr%2Bjson&latest=true&grid_label=gn&source_id=CNRM-ESM2-1,IPSL-CM6A-LR,MPI-ESM1-2-HR,MPI-ESM1-2-LR,UKESM1-0-LL&experiment_id=historical,ssp126,ssp245,ssp585&member_id=r1i1p1f1,r1i1p1f2&limit=10000&fields=title,size,id,checksum&table_id=Omon&variable_id=tob,sob,o2b,phb). Repeat the query with the variables and tables in section 1, retain the specified member for each model and count unique filenames intersecting the months in section 3. Subtract the current selection for existing variables. Catalogue versions and replica availability can change.

Variable definitions follow the [CMIP6 monthly ocean table](https://github.com/PCMDI/cmip6-cmor-tables/blob/main/Tables/CMIP6_Omon.json). Published dates and field names were checked against the [GLORYS daily](https://stac.marine.copernicus.eu/metadata/GLOBAL_MULTIYEAR_PHY_001_030/cmems_mod_glo_phy_my_0.083deg_P1D-m_202311/dataset.stac.json), [GLORYS monthly](https://stac.marine.copernicus.eu/metadata/GLOBAL_MULTIYEAR_PHY_001_030/cmems_mod_glo_phy_my_0.083deg_P1M-m_202311/dataset.stac.json) and [hindcast monthly](https://stac.marine.copernicus.eu/metadata/GLOBAL_MULTIYEAR_BGC_001_029/cmems_mod_glo_bgc_my_0.25deg_P1M-m_202406/dataset.stac.json) metadata.
