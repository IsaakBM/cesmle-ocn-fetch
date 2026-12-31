# Local validation — 2026-10-22

The uncommitted Python smoke-test controller and its builder/tests were replaced
with Bash scripts. CDO subsets inputs; Bash plans/submits Slurm jobs and compares
outputs. Existing exporter implementations and scientific routines are unchanged.

Reference: 09945d90e60e0f2ede938b671ce8b8033eb881c7.
Experimental: f53800a6786e2c98f3571ed15682ca8c1e48658b.

## Executed checks

`test_local.sh` passed using Bash 5.2, CDO, ncgen, and an existing temporary
Python environment for the unchanged exporters. A fake sbatch/sacct executed
eight actual exporter runs locally on synthetic NetCDF spatial samples.

- Original and experimental runner arguments matched after test-path normalization.
- Parquet and GeoTIFF file inventories and complete bytes matched.
- Provenance and manifests matched after destination-path normalization.
- Source fixtures remained unchanged; planning submitted no jobs.
- Invalid output roots, submission without its explicit flag, repeated submission,
  and modified provenance were rejected; a failed comparison removed stale PASS.

## Limits

No SSH, real Slurm submission, production-data run, or full scientific pipeline
execution was performed. Cluster environment compatibility, resource limits,
accounting visibility, representative wet input selection, and production-data
agreement remain for the user-run smoke test. This validates the test harness
and the targeted export runner change, not all scientific results.

The test kit remains uncommitted in the experimental worktree. Main was not edited.
