# Trace a paper field

1. Select one row in [paper_products.csv](paper_products.csv). Pipe-separated values give intended scope. Read `method_status` and `known_gap` alongside `main_runner` and `pilot_dependency`. A runner path alone cannot establish scientific approval.
2. Check model coverage in the [model summary](ipcc_esgf_nci_cmip6_model_summary.csv). Match each `model_members` pair to `source_id` and `member_id` in the [combined acquisition catalogue](ipcc_esgf_nci_cmip6_ocean_plus_siconc_wget_manifest.csv). Check sea ice separately against the [sea-ice coverage table](ipcc_esgf_nci_cmip6_siconc_check_coverage.csv). Trace `current_speed` through both velocity components.
3. Verify actual versions, units, calendars, source checksums and complete months before treating any selection as available. The [offline inventory tests](../../tests/test_paper_products.py) check mappings and dependencies. They cannot validate data values.

Use the [read-only graph](../../docs/ocean_pipeline.md#what-the-workflow-checks)
to obtain a selection-specific file list, required months and declared digests.
An optional local byte check covers only the named CMIP6 inputs. Keep trusted
baseline checks and decoded product validation separate.

Keep discovery exports, replica URLs, the storage tree and the path audit as
dated evidence. Review access terms and site details before redistribution.
Return to the [project guide](../../README.md).
