# Ocean delivery pilot

The pilot organizes validated NetCDF sources and builds a **private catalogue**
for review. It never replaces files on SB5 or deploys the Shiny app. Its private
`current` link changes only after all selected products pass validation. Existing
oxygen rebuild packages and job state remain independent.

## Inputs and outputs

| Selection | Result |
|---|---|
| `--input /path/to/downscaled` | Organizes model files under `future/model/member/scenario/variable/window/resolution`, keeping monthly and seasonal subdirectories |
| `--input /path/to/ocean_downscaling_products` | Reads curated baseline, member and ensemble NetCDF files |
| `--published-o2 8` | Requires the published oxygen receipt and the original coverage comparison for group 8. Also accepts ranges such as `0-152` after publication. |
| `depths` | Native depth centres through 600 m, inclusive |
| Surface fields | One unbinned field under `depths` per source |
| Model counts | Individual depths only. Published oxygen count files retain their hash-checked wet masks. Counts are never averaged across layers or sent to the viewer. |
| Shiny | Whole-window 0.05° GeoTIFFs and COGs for individual depths and surface fields |

The current model list, realizations, SSPs, windows and 17 periods come from
the oxygen rebuild plan. The 11 supported variables come from the time audit. Diagnostic-only `zooc` is excluded.
The archived `layers` and `pelagic` products are excluded from every format.
Original 3D NetCDF files retain all depths. The separate `bydepth` workflow
remains available for individual depths beyond 600 m.
Current speed and ensemble statistics must already
exist as validated inputs. This workflow does not calculate those fields.

Use only approved input trees. Discovery describes what exists and cannot
establish that a tree contains every intended product. Compare the plan with
the release inventory. Future oxygen in the SB5 directory tree is excluded
from generic discovery. Select it explicitly with `--published-o2`. A validation
receipt alone is insufficient. The receipt must match the pinned worker,
canonical paths, 16 curated sources, coverage and source hashes. Group 8 also
requires the pinned trial CSVs in the local comparison cache or operations kit.

## Preview and run locally

Use Bash 5, Python 3.11 or newer, NumPy, SciPy, xarray, netCDF4, pandas,
PyArrow, GDAL tools and Python bindings, CDO and NCO. Run from the repository
root with these dependencies on PATH. Choose a new private workspace outside
the source tree and SB5. Its parent directory must exist. The filesystem needs
advisory locks, hard links, symbolic links and atomic rename.

```bash
tool=scripts/tools/delivery/delivery.py
input="$HOME/delivery-test/ocean_downscaling_products"
work="$HOME/delivery-test/private"

python3 -B "$tool" plan --input "$input" --variables o2 --period whole
python3 -B "$tool" run --input "$input" --variables o2 --period whole --workspace "$work" --slots 1
python3 -B "$tool" status "$work"
```

Use `--scenario ssp585`, `--period 07` or `--period DJF` for narrower selections.
Inspect `current/catalogue.json` and the manifests in the private product trees.
Read a single resolved release directory for a consistent view across files.
Do not edit the linked files in place.

## One allocation on GRIT after a separate deployment review

The Slurm wrapper is prepared for a private pilot. It has not been tested on
GRIT. First check the installed code, source publication, quota, available
space and the time and memory needed for a representative source. Start with
one slot. Two slots allow two independent source files to be processed at once.
The wrapper requests 512 GiB and two CPUs for the allocation, excludes
hpc-09, hpc-11 and hpc-17 and submits no child jobs.

From the reviewed checkout, an example for a **published** group 8 is

```bash
work="/home/hpc-scratch/$USER/ocean-delivery-pilot"
python3 -B scripts/tools/delivery/delivery.py plan --published-o2 8
sbatch scripts/runners/products/run_ocean_delivery.slurm.sh --published-o2 8 --workspace "$work" --slots 1
python3 -B scripts/tools/delivery/delivery.py status "$work"
```

A single allocation has a 48-hour limit. Full-catalogue throughput and capacity
remain unmeasured. If a run ends early, check accounting and worker logs before
repeating the command with the same workspace. A hard termination can leave
the last progress report showing a running task.

## Validation and recovery

Each source has a checkpoint keyed by source content, scope and code hashes.
The worker decodes individual-depth and surface values against the source, checks
time coordinates, masks and spatial axes, compares Parquet coordinates and
values, verifies viewer copies and decodes raster values with their scale.
It checks every COG against the corresponding NetCDF. Worker logs are under
`objects/*/logs`.

Unchanged sources reuse verified output files. A changed source regenerates
its applicable products together. An interrupted source starts again.
Completed sources can be reused even after an interruption during manifest
assembly. Each replacement combines selected products with the other verified
entries from the prior private catalogue. Duplicate destinations, inconsistent
manifest rows, broken checkpoints or changed inputs prevent activation.

Hard links avoid duplicating unchanged payloads between private releases.
Retained versions, failed attempts, changed files and metadata still consume
space. There is no automatic deletion. Promotion to the shared catalogue,
historical cleanup and deployment to Shiny remain separate future work.

## Offline regression checks

```bash
python3 -B scripts/tools/delivery/test_delivery.py -v
DELIVERY_TESTS=yes python3 -B scripts/tools/delivery/test_delivery.py -v
```

The second command exercises the real export tools with small synthetic
inputs, including a failed catalogue switch and a selective restart.

## Migrating the catalogue

The original workers and runners are frozen at commit `d98bbad`. See
[the archive record](../legacy/deprecated/README.md#vertical-products).
Installed older kits retain their original export commands. Use the updated
workers for new deliveries. This change does not require restarting oxygen.

1. Preserve the old release. A workspace with aggregated entries cannot be
   partially refreshed. Choose a new private workspace and inventory all
   intended inputs. Never use old layers as native depths.
2. Reconcile each source, variable, period, grid and depth against the release
   inventory. Include unbinned surface fields. For each viewer tree check that
   `depths_geotiff_manifest.csv` and `geotiff_manifest.csv` describe the same
   unique paths under `depths/`. The private worker derives its count per
   source. The standalone COG runner takes `EXPECT_DEPTHS_ROWS` from the
   reviewed inventory. Do not reuse the previous combined row count.
3. Test the matching Shiny release with new indexes and caches. Confirm maps,
   profiles and downloads before switching the active paths. Keep the previous
   viewer catalogue intact for rollback.
4. After approval, record the original paths, sizes and SHA-256 checksums of
   the six retired SB5 trees matching
   `ocean_downscaling_products_{layers,pelagic}{,_geotiff,_parquet}`. Include
   the retired subtrees from both sample trees, their original manifests,
   and a record of the code revision and input generation. Label historical
   oxygen as superseded. Keep the archive outside active discovery roots,
   for example `/home/SB5/archive/deprecated_vertical_products_<date>/`.
5. Verify no writers or readers depend on the old paths. Prefer same-filesystem
   moves to an unused destination preserving relative paths. Verify every file
   against the inventory and document the reverse mapping before freezing
   access. Restore the prior matched catalogue and viewer if validation fails.

No command in this pilot moves or removes shared products.
