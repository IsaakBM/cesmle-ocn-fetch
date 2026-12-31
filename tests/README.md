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

## Preview the COG runner

From the project root, with `SOURCE_ROOT` pointing to an existing staged tree,
use `DRY_RUN=yes ./scripts/runners/products/run_create_cog_sample_products.sh`.
The default on this checkout is a read-only plan. It lists selected subtrees
or describes the requested `single` or `validate_only` job. It does not check
raster contents, run the worker, create logs or contact Slurm. Only
`DRY_RUN=no` requests submission. The historical guide pairs a preview with
a submission, so avoid running that whole block as a preview. Other revisions
can still submit on a dry run.

Run `python3 -IB tests/test_cog_runner.py -v` for isolated checks with a
temporary catalogue, a stand-in worker and recording scheduler commands.
