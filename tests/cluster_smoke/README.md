# Bash/CDO cluster smoke test

The test workflow is Bash/Slurm. CDO makes small spatial subsets. There are no
new Python controllers or numerical modules. The unchanged Parquet/GeoTIFF
exporters still use their existing embedded Python and export environment.

This bundle contains original scripts from main `09945d9` and experimental scripts
from `f53800a`. It does not modify or switch the cluster checkout at
`/home/sandbox-sparc/cesmle-ocn-fetch`. No git fetch, push, or merge is needed.

## 1. Transfer and unpack — you run this

On your Mac:

```bash
scp /private/tmp/cesmle-bash-smoke-test.tar.gz grit:~/
```

On the cluster (choose a new kit directory if this one already exists):

```bash
mkdir -p /home/SB5/reorganization_smoke_test &&
mkdir /home/SB5/reorganization_smoke_test/bash_kit &&
tar -xzf ~/cesmle-bash-smoke-test.tar.gz \
  -C /home/SB5/reorganization_smoke_test/bash_kit &&
cd /home/SB5/reorganization_smoke_test/bash_kit
cp settings.example.sh settings.sh
```

Use Bash 4+, CDO, and the working export environment on PATH. Set EXPORT_PYTHON
in settings.sh to the existing environment used for your exports. This workflow
does not install packages or change your cluster environment.

## 2. Select two completed files and small wet boxes

Edit settings.sh with one completed fine-layer NetCDF and one completed pelagic
NetCDF from these roots:

```text
/home/SB5/ocean_downscaling_products_layers/
/home/SB5/ocean_downscaling_products_pelagic/
```

To list candidates without writing production files:

```bash
find /home/SB5/ocean_downscaling_products_layers -type f -name '*.nc' | head -20
find /home/SB5/ocean_downscaling_products_pelagic -type f -name '*.nc' | head -20
```

Select a current-model baseline/future product with one timestep and one depth
layer. Verify that its producing job has finished. Directory timestamps do not
prove completion. Do not select a file currently being written.

LAYERS_BOX and PELAGIC_BOX are CDO's **one-based**
`first_x,last_x,first_y,last_y` indices, at most 32x32. Choose a known wet region.
The example 1,32,1,32 is a placeholder and may be land or outside usable coverage.
Use `cdo -s griddes <file>` to inspect the grid. Each family may use a different
box. No numerical operation is changed; both code versions use the same samples.

## 3. Prepare with CDO — no submissions

```bash
bash prepare.sh settings.sh --completed
```

This creates `/home/SB5/reorganization_smoke_test/run_01/` (or RUN_NAME from
settings.sh), copies the pinned code snapshots, and uses `cdo selindexbox` to
write isolated NetCDF samples. Source files are only read. They are hashed before
and after sampling, and visible input locks are rejected. Full-file hashing adds
read I/O; use an appropriate node if login-node policy restricts data reads.

Existing run directories are rejected. Preparation failures leave their partial
test directory for inspection; select a new RUN_NAME rather than overwriting it.
Do not change settings for an existing prepared run.

```text
run_01/
  code/{reference,experimental}/
  inputs/{layers,pelagic}/
  reference/                  Original export outputs
  experimental/               Experimental export outputs
  scratch/                    Per-job temporary directories
  jobs/                       Generated, reviewable Bash submission commands
  logs/                       Planning and Slurm logs
  reports/                    Input summaries and comparison results
```

All outputs, logs, and temporary files are routed inside this run. The standard
production paths and active checkout are not destinations. Preparation rejects
symlinked test roots. Never replace run subdirectories with symlinks.

## 4. Plan and inspect — still no submissions

```bash
bash plan.sh settings.sh
cat /home/SB5/reorganization_smoke_test/run_01/jobs/*.sh
```

The real Bash runners run with sbatch intercepted. Their hard-coded production-log
mkdir is also intercepted, so planning does not create or write production logs.
Exactly one job is required per runner/version, and the original versus
experimental runner arguments must match after normalizing test-root prefixes.

This produces eight Bash job commands: two input families × two export formats ×
two revisions. Original worker source, partition (`grit_nodes`), five CPUs, export
settings, and runner defaults are retained. Only test routing and resource limits
are overridden: logs/cwd/scratch are isolated, memory is 4G, time is ten minutes,
and email notifications are disabled. Production environment overrides are not
inherited. These small resource limits must still be verified on your cluster.

Inspect reports/*.raw-arguments, logs/*.plan.log, and jobs/*.sh before submission.
Do not edit generated jobs; their hashes are checked before submission.

## 5. Submit explicitly — only you run this

```bash
bash submit.sh settings.sh --submit
cat /home/SB5/reorganization_smoke_test/run_01/jobs.tsv
```

The eight jobs use afterok dependencies and run sequentially to limit additional
load. They still compete for cluster resources. Submission is allowed only once
per run. A failure or ambiguous scheduler reply requires inspection of jobs.tsv,
logs/*.submit.*, and squeue; do not blindly remove the submission marker and retry.
If a worker fails, later jobs remain dependent. Cancel only recorded test jobs if
you abandon the run. No script cancels production jobs or performs cleanup.

## 6. Compare after all jobs complete

```bash
bash compare.sh settings.sh
cat /home/SB5/reorganization_smoke_test/run_01/reports/PASS.txt
```

Comparison requires all eight IDs to be COMPLETED with exit 0:0 in sacct. It
requires matching output inventories and **byte-identical Parquet and GeoTIFF
products** using cmp. This checks the complete encoded file, including metadata;
it is stricter than a decoded numerical comparison. Provenance JSON and GeoTIFF
manifests must also match after replacing only reference/experimental destination
prefixes. Input, code, settings, and generated-job hashes are checked.

A cmp failure is a difference to investigate, not automatically proof that the
scientific results changed. For a GeoTIFF discrepancy, gdalinfo -checksum on both
files helps inspect pixels and metadata. Parquet discrepancies need a separate
format-aware investigation using the existing export tools. This kit does not
silently ignore encoding differences or introduce another comparison framework.

Keep settings.sh, checksums.sha256, jobs.tsv, logs/, and reports/ as evidence.
A small spatial sample does not validate a complete scientific release. Cleanup
is manual and should happen only after every test job has stopped.

## Local build and verification

From the experimental repository checkout:

```bash
bash tests/cluster_smoke/build_bundle.sh /private/tmp/cesmle-bash-smoke-test.tar.gz
```

The builder reads the pinned revisions with git archive; it does not change any
branch. `test_local.sh` exercises this Bash workflow with synthetic NetCDFs and
a fake scheduler; it never contacts the cluster. See LOCAL_VALIDATION.md in the
repository for the recorded local result.
