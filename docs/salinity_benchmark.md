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
