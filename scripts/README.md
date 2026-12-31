# Ocean processing scripts

Start with the [paper inventory](../data/manifests/paper_products.csv).
The [Python planner](ocean_pipeline.py) is the offline entry point.
[Field selection](lib/paper_selection.py) resolves inventory rows and sparse periods.
[Workflow dependencies](lib/paper_workflow.py) select the source files and
connect preparation to member, ensemble and delivery checks.
[Replay](paper_monitor.py) reconciles disposable attempts. See the
[workflow suites](../tests/README.md) for the older test commands.
The paths below describe the existing scientific workflow. Running a shell
wrapper can write files or submit work.

## Follow one member

| Stage | Entry points | How to read the result |
| --- | --- | --- |
| Discover and acquire | [R discovery](R/discover_ipcc_esgf_nci_cmip6.R), [manifest fetch](R/fetch_ipcc_esgf_cmip6_manifest.R), [Bash adapters](bash/) | Resolve source, member and replica before checking downloaded months. GLORYS and BGC have separate downloads. |
| Prepare fields | [CMIP6](runners/ipcc_esgf/), [GLORYS](runners/glorys/), [BGC](runners/global_ocean_biogeochemistry_hindcast/) | Runners choose paths and settings. [Core Slurm workers](core/) prepare monthly grids, interpolate applicable depths and compute climatologies. Keep the monthly-file and time-series variants separate. |
| Estimate change | [Delta runner](runners/ipcc_esgf/run_delta_from_climatologies.sh) | Compare like periods. Keep the chlorophyll log ratio and its exclusion mask separate from additive changes. |
| Transfer to a baseline | [Baseline selector](runners/ipcc_esgf_to_hindcast/run_add_anomaly_to_baseline_with_coastal_fill.sh) → [generic runner](runners/downscaling/run_add_anomaly_to_trusted_baseline_with_coastal_fill.sh) | Despite its name the selector routes both baseline families. Preserve [member discovery](lib/ipcc_esgf_discovery.sh). Corrected oxygen requires its separate pilot method. |
| Validate and deliver | [Product runners](runners/products/) and [workers and audits](tools/) | Prefer the GLORYS-coast hindcast remap. Retain plain remapping for comparison. Derive speed per model before ensembles. Check counts, support and catalogue coverage before export. |

## Keep separate

- **[Historical replay](../legacy/README.md)** includes the [older Slurm scripts](../legacy/scripts/slurm/) and [deprecated workflows](../legacy/deprecated/README.md). Preserve CESM/RCP85, non-coastal addition and old gap patches for provenance.
- **Branch-specific delivery** includes six historical fine-layer and pelagic
  runners on main. Keep their [shared selector](lib/delivery/vertical_subtrees.sh)
  in the same checkout. The runner paths, resource settings, bin definitions
  and output naming stay with their callers. The individual-depth splitter
  separately identifies the variable after model, member or statistic and scenario.
  See the [disposition table](../docs/README.md) before using historical examples.
- **Storage administration** includes [path scanning](R/audit_pipeline_path_assumptions.R), [storage assessment](bash/assess_sb5_storage_migration.sh), layout preparation and archiving. Keep site reports private. Preparation and archiving change storage.
- **Operational safeguards** have independent approvals. Keep their pinned launchers, guard, checkpoints and execution packages separate from [synthetic planning](../docs/ocean_pipeline.md). An array throttle alone cannot authorize the next element.

Keep relative paths, embedded programs and scheduler directives intact. New
release inventories must account for every script, including local files,
before comparison with the [historical guide](../docs/pipeline_reference.md).
