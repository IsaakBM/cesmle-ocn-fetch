# Choosing a workflow check

Run `python3 -IB -m unittest discover -s tests -v` from the project root for
the local paper checks. See the [planner prerequisites](../docs/ocean_pipeline.md)
for the pinned companion checkout, node table and private evidence.
The [workflow tests](test_paper_workflow.py) exercise file selection, synthetic
delivery and restart. The [delivery tests](test_delivery_selection.py) compare
six runner paths with the Git baseline using recording commands. They share
the [field selectors](workflows/delivery_checks.py) with the opt-in suite.

## Opt-in workflow suites

The files under `workflows/` are outside default test discovery. The established
commands still accept named test selectors. Keep this directory with the two
entry points when packaging tests.

| Scope | Canonical cases | Existing command |
| --- | --- | --- |
| Calendar and coverage | [Coverage](workflows/coverage_cases.py) | `python3 scripts/tools/test_climatology_monthly_coverage.py` |
| Scientific workers and publication | [Safeguards](workflows/safeguard_cases.py) | `python3 scripts/tools/test_pipeline_safeguards.py` |
| Runner selection and settings | [Runner cases](workflows/runner_cases.py) | Included in the safeguard command |

The coverage and safeguard suites exercise scientific dependencies and workers.
To isolate the delta submission fixtures, use
`python3 -IB tests/workflows/runner_cases.py MonthlyDeltaRunnerTests -v`.
These use empty local inputs and a recording stub. The separate spool test
invokes a temporary worker copy. The delivery selector fixture reads each
worker's own defaults, including historical depth bins. It tests explicit
`VARS=o2` on member and ensemble paths without invoking the splitter.

## Preview staging and COGs

Follow the [Phase 5 input contract](../docs/phase5_delivery.md#preview-the-viewer-subset)
for the two read-only commands. Both require a reviewed list, original
tree, list fingerprint and saved node table. A staged tree alone is
insufficient. The historical submission examples can still submit jobs.

Run `python3 -IB tests/test_paper_delivery.py -v` with `PAPER_NODE_TABLE`
set to exercise both current previews. The [COG regression suite](test_cog_runner.py)
retains mixed-tree preview examples against the local `beea468` Git object
and checks the explicit historical submission path with recording commands.

## Check private NetCDF outputs

With the local node table and a Python environment containing NumPy and
netCDF4, run `python3 -IB tests/test_paper_netcdf.py -v`. These
[fixtures](test_paper_netcdf.py) exercise the private writer and read the
stored values back. A skipped module does not verify NetCDF extraction.

## Check derivative files

With `PAPER_NODE_TABLE` exported and the [format dependencies](../docs/phase5_delivery.md#3-generate-and-check-derivatives-from-the-same-selection)
available, run `python3 -IB tests/test_paper_derivatives.py -v`. The
[tests](test_paper_derivatives.py) create and reopen disposable GeoTIFF,
Parquet and COG files. They cover missing cells, valid zeros, contributor
counts, wet masks, viewer eligibility, large batches and corruption.

## Check private catalogue recovery

With the same dependencies, run `python3 -IB tests/test_paper_catalogue.py -v`.
The [catalogue tests](test_paper_catalogue.py) interrupt disposable writers,
check competing processes, reconcile both sides of the private switch and
reject stale inputs, changed masks, manifest drift and missing history.
