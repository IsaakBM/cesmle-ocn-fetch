# Does the coastal-fill optimization preserve salinity?

[Validation guide](pipeline_validation_and_release.md) · [Original worker](../scripts/core/add_anomaly_to_baseline_with_coastal_fill.slurm.sh) · [Opt-in changes](../scripts/lib/salinity_coastal.py) · [Benchmark](../scripts/tools/benchmark_salinity.py) · [Tests](../tests/test_salinity_benchmark.py)

This local comparison covers whole-period additive salinity only. The
original is the unchanged worker at `beea468c7bda02b78059641ee6680923b43394ff`
with SHA-256 `ece5e2c9a7ee9ce68579eaea5ce66d22c88d433e5b39accf9c2d5a80d63c8ef0`.
It ran in the isolated group 4 attempt that reached its time limit before
writing a candidate. That attempt provides no completed timing or reference
values for this benchmark.

The candidate adapts two operations from pilot `6fe074f`. It computes
the finite wet donor mask once per plane, then uses the same ordered
radius search, donors, weights and reductions. Repaired cells can donate
only in the later propagation pass. For final shallow gaps it scans
levels across columns and copies the first finite salinity upward.
Interior gaps and wholly missing columns stay missing.

The adapter checks the original bytes and insertion points before building
the candidate in memory. The shared worker, normal callers and release
pins stay unchanged. Both arms keep the 12-cell search, power 2, target of
four donors, top anomaly fill, wet-mask propagation, zero-change fallback,
additive formula and zero lower bound. Neither uses paired oxygen fields,
fractional corrections, oxygen missing-support rules or revised time metadata.

## Preserve spatial metadata in a new local replay

The diagnostic at depth index 3 traced coordinate attribute loss
to the lower-bound `xr.where` in both programs. The two planes matched
each other and the retained calculation exactly. Both differed from the
historical reference at 10,978 filled cells. Restoring metadata does
not resolve that numerical discrepancy.

Use the [opt-in replay command](../scripts/tools/replay_salinity_metadata.py)
from the repository root outside Slurm with Bash, NumPy, xarray and netCDF4.
Set `BASELINE` and `ANOMALY` to absolute, canonical paths to the two
[reviewed local parents](#prepare-a-restricted-comparison). This example
uses the previous coastal tile at zero-based row 1402 and column 4286.
It retains all 50 depths and runs one original and one optimized calculation.

```bash
umask 077
PRIVATE="$(mktemp -d)"
PRIVATE="$(cd "$PRIVATE" && pwd -P)"
python3 -IB scripts/tools/replay_salinity_metadata.py \
  --baseline "${BASELINE:?Set the GLORYS baseline path}" \
  --anomaly "${ANOMALY:?Set the remapped salinity anomaly path}" \
  --tile 1402 4286 96 128 --pairs 1 --destination "$PRIVATE/coastal"
```

Without those parents, use the same private directory setup and run
`python3 -IB scripts/tools/replay_salinity_metadata.py --synthetic --pairs 1 --destination "$PRIVATE/smoke"`.
Each destination must be new. Inspect `01-original/result/` and
`01-optimized/result/` alongside `plan.json` and `comparison.json`.
The plan records the [metadata adapter](../scripts/lib/salinity_metadata.py)
as `module`, the two adapted program hashes and the unchanged benchmark
hash, source revisions, settings and input hashes. The command accepts
only bounded crops of the pinned parents or the built-in synthetic fixture.
It cannot run a global field, submit a job or publish a result.

The adapter checks the frozen module and program hashes. It snapshots
longitude, latitude and depth units and the positive-down direction from
the verified baseline after input grid checks. After assignment and time
stamping, it restores only missing attributes on identical coordinates.
An invalid parent, conflicting attribute, changed coordinate or unsuccessful
readback of the temporary NetCDF stops the replay before replacement.
The [offline regression](../tests/test_salinity_metadata.py) compares both
outputs with their respective frozen runs, including
time, bounds, masks, decoded values, counters and an empty deepest level.

The benchmark below and its original program factory still identify the
historical programs. Only the opt-in command selects the adapter. For any
new calculation, pin the adapter and both generated scripts separately,
retain the old hashes for comparison and check the written axes.

## Check baseline support on the full grid

The [offline checker](../scripts/tools/check_salinity_coverage.py) applies
the revised coverage rule only to the pinned whole-period salinity case.
The frozen historical comparison still requires a valid pair at every depth.
The deepest plane at index 49 (5,727.917 m) has no valid baseline cells.
All 25,927,200 cells there were masked in the baseline and both stored
outputs, with identical mask hashes. The anomaly had 151,500 valid cells
there. Its coverage cannot extend the baseline domain. Baseline counts
matched the paired valid counts from the original comparison at all 50 depths.
Counts alone cannot establish cellwise agreement with the baseline.

The full-file check uses the following criteria.

1. Verify hashes, ordered coordinates, dimensions and decoded masks on the
   full native grid. Account for every cell. Reject missing levels, invalid
   coordinates, infinities and undeclared missing values.
2. At each supported depth require the candidate and reference masks to
   match the baseline cell by cell and each other. Require every supported
   cell to have two finite, nonnegative, exactly equal values. Count valid
   zeros. This example recorded no final upward output fills. A different
   mask policy or new upward extension needs its own review.
3. Only for the verified empty baseline plane at index 49, retain the depth
   and require both outputs to be entirely masked. Report zero support and
   no numerical comparison there. Fail any unexpected empty level, invented
   value, mask movement, changed baseline or missing evidence.
4. Keep QC counts, metadata, time and lineage gates independent.
   The historical anomaly bounds conflict predates remapping.
   Check decoded dates against the future parent through subtraction and
   remapping. Missing historical reference units and unauthenticated
   job-time inputs and worker identity remain unresolved.

### What the full-grid validation established

The retained calculation and historical reference each matched the
baseline mask at all 1,296,360,000 positions across 50 depths. Of these,
705,031,266 had baseline support. The six historical QC counts matched.
**Exact agreement failed.** At zero tolerance, 167,267 values differed
across 48 depths, with a maximum absolute difference of 7.10543 × 10⁻¹⁵.
Scientific approval remains withheld.

The retained file lacks the three spatial units and the depth direction.
Restoring those four attributes on a private copy preserved all decoded
values, masks, coordinates and times on readback. A separately written
plane at index 3 also passed readback. These checks used existing results.
They did not rerun the full calculation or modify the historical files.

### Reproduce the earlier assessment from saved evidence

Set `FULL_RECORDS` and `DEPTH_RECORDS` to the private `records` directories
for the original full-grid comparison and depth diagnostic respectively.
This reads the two pinned
manifests and checks every receipt hash without opening the grids.

```bash
python3 -IB scripts/tools/check_salinity_coverage.py receipts \
  --full "$FULL_RECORDS" --diagnostic "$DEPTH_RECORDS"
```

Expect exit 1 and `WITHHELD`. These two earlier records establish that
candidate and reference masks matched each other at every cell. They
include direct baseline mask checks only at indices 3 and 49, with
counts alone for the other 48 levels. Index 49 has no numerical test.
The report leaves `coverage_passed` null. The six historical counters
match, but the value differences and missing candidate coordinate
attributes remain. A new coverage rule cannot revise a historical result.

### Verify a separately prepared candidate

Use the same baseline and anomaly as the restricted comparison, the pinned
historical reference and a complete native candidate from either adapted
program. Supply absolute canonical paths and the candidate and worker-log
SHA-256 values recorded for the same run. Keep both comparison files
unavailable to the calculation. The checker only reads existing files.
The crop command above cannot supply a full-grid candidate.

```bash
python3 -IB scripts/tools/check_salinity_coverage.py files \
  --baseline "$BASELINE" --anomaly "$ANOMALY" --reference "$REFERENCE" \
  --candidate "$CANDIDATE" --candidate-sha256 "$CANDIDATE_SHA256" \
  --log "$WORKER_LOG" --log-sha256 "$WORKER_LOG_SHA256"
```

The checker rehashes the files, reads 64 latitude rows at a time and reports
coverage, exact values, candidate attributes, time and counters separately.
Exit 0 indicates that these comparison checks passed. The known anomaly
clock conflict and reference lineage still require scientific review.
The result always withholds publication. Missing or changed evidence stops
the check. Retain the original admission and execution receipts separately.

For the [integrated regression](../tests/test_salinity_coverage.py), run
`python3 -IB tests/test_salinity_coverage.py -v`. It checks both corrected
arms against a frozen calculation using small private 50-level NetCDFs.
The fixture includes the inherited anomaly epoch and a fully masked last
baseline plane with valid anomaly cells. A separate analytic grid tests
strip boundaries, matching mask shifts and one-step numerical changes.

## Reproduce the synthetic comparison

From the project root use Bash and a Python environment with NumPy,
xarray and netCDF4. Use a local session outside Slurm.

```bash
umask 077
PRIVATE="$(mktemp -d)"
PRIVATE="$(cd "$PRIVATE" && pwd -P)"
python3 -IB tests/test_salinity_benchmark.py -v
python3 -IB scripts/tools/benchmark_salinity.py --synthetic --pairs 4 \
  --destination "$PRIVATE/matched"
```

The fabricated 0.05° grid has 50 depths and 64 × 96 horizontal cells,
a dry barrier wider than the donor search, a disconnected wet basin,
shallow gaps, a true zero change and a negative sum requiring clipping.
Use a fresh destination. Keep `plan.json`, the two input files, per-run
NetCDFs, logs and `comparison.json` together. Each pair alternates the
first arm. Wall time includes the worker process, reads, writes and logging.
It excludes preparation, hashing and independent verification. The
original logs stage transitions. The candidate also logs every depth in
the bounded search and propagation.

Compare only completed pairs. Require identical spatial coordinates, time
and bounds, variable schemas, metadata, masks and decoded values with zero
absolute and relative tolerance. Require every diagnostic once, including
the six historical counters for local fill, forced fill, zero fallback,
top anomaly fill and lower and upper clipping. Compare the subset counts
between arms. Global historical counts do not apply to a crop. Missing
evidence or a changed input stops the comparison. An interrupted directory
cannot be resumed or adopted as a checkpoint.

Four matched pairs on local Apple silicon gave median wall times of 3.931 s
and 2.898 s, respectively. All eight files had identical bytes. The
26.3% elapsed-time reduction describes this fixture and software environment
only. It does not predict performance on another machine, mask or grid.

## Prepare a restricted comparison

The benchmark also accepts two already available, read-only local parents
with the reviewed whole-period SHA-256 values. Use the GLORYS 2006–2014
baseline and the remapped IPSL-CM6A-LR r1i1p1f1 SSP2-4.5 salinity change
for 2050–2060 at 0.05°. Supply no historical result. Choose a coastal
extent before timing and record the zero-based row and column offsets.
The following form requires those private inputs and a new destination.

```bash
python3 -IB scripts/tools/benchmark_salinity.py \
  --baseline "$BASELINE" --anomaly "$ANOMALY" \
  --tile "$ROW" "$COLUMN" 96 128 --pairs 4 \
  --destination "$PRIVATE/coastal"
```

Each side must span 26–256 cells. The crop keeps all 50 levels, raw values,
coordinates and source attributes. Check that the selected field actually
exercises the intended fill stages. The crop boundary can remove donors
and change propagation far into the tile. This comparison tests two
implementations on the same crop. Global validation, anomaly time-bounds
review, salinity convention, reference units and provenance remain open.
The CLI refuses a Slurm session. A separately admitted site adapter can
call the same bounded measurement routine after verifying and cropping
both parents. It must independently enforce the reviewed code and input
hashes, frozen runtime, eligible CPU, private storage and wall time. The
adapter and its site-specific records stay outside this repository.

OpenAI Codex prepared the selective adaptation and local checks for
Isaac Brito-Morales. Independent scientific approval remains pending.
