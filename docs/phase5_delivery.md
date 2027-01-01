# Phase 5 · From accepted ocean fields to a delivery catalogue

[Project guide](../README.md) · [Paper inventory](../data/manifests/paper_products.csv) · [Validation](pipeline_validation_and_release.md) · [Offline workflow](ocean_pipeline.md)

**Active alongside scientific validation.** Phase 5 will organise accepted
NetCDF files and automate their conversion, checking and selective recovery.
The first integration target is a private catalogue that another researcher
can trace back to each original field. The [offline delivery planner](../scripts/lib/paper_delivery.py)
and both read-only previews check the proposed selection. A separate
[NetCDF step](../scripts/lib/paper_netcdf.py) now creates private copies
and reopens native slices for comparison. The [derivative step](../scripts/lib/paper_derivatives.py)
builds and checks a separate private output tree. The [private catalogue](../scripts/lib/paper_catalogue.py)
adds per-source recovery and a local switch between complete releases.
There is no live delivery controller.

This is the first offline reconciliation of local Git revisions. The decisions
below define what to integrate and how to test it. No scientific worker,
public catalogue, viewer, archive or active data path changes in this step.

## What to carry forward

Main and `codex/oxygen-correction-pilot` share base `2ac961f`. The pilot's
`docs/ocean_delivery.md` and `scripts/tools/delivery/test_delivery.py`
describe each version's intended behaviour. Inspect the revisions without
switching checkouts or relying on the current branch tips.

```bash
git show 4d3f447:docs/ocean_delivery.md
git diff --stat d98bbad 4d3f447
git diff 4d3f447 6fe074f -- scripts/tools/delivery/
git diff 4d3f447 beea468 -- scripts/runners/products/run_create_cog_sample_products.sh
```

| Source | Decision |
| --- | --- |
| Main `beea468` | Keep the [paper selection rules](../scripts/lib/paper_selection.py), [dependency graph](../scripts/lib/paper_workflow.py), sparse group identities, guards, corrected depth selector (`7c0fd91`) and [COG preview](../scripts/runners/products/run_create_cog_sample_products.sh) (`78b8732`). Main still carries the historical aggregation routes and mixed viewer defaults. |
| Pilot `d98bbad` · local tag `archive/vertical-products-d98bbad` | Keep as the complete historical implementation. Reuse the design of `scripts/tools/delivery/delivery.py` for source checkpoints, immutable objects, progress, merged manifests and a private catalogue switch. Its ordinary products include both depths and layers. Retain that behaviour only for historical comparison. |
| Pilot `4d3f447` | Use the depth-only changes to `products.py`, `delivery.py`, their tests, split/export guards, staging and COG checks as the integration candidate. Preserve the rejection of mixed catalogues. The pilot moved seven historical scripts. Keep their main paths intact through consumer review. |
| Pilot tip `6fe074f` | The subsequent change inside `scripts/tools/delivery/` is the trial lookup in `products.py` from `PIN` to `REFERENCE_PIN`. Keep that dependency within receipt validation. Do not import the branch, restoration tooling or a private operations kit into the general workflow. |

The pilot imports `common`, `time_audit` and `exports` from
`scripts/tools/oxygen_pilot/operations/`. They depend on rebuild settings,
product definitions, publication receipts and checkpoint utilities.
The pilot takes models, members, scenarios, windows and periods from
the rebuild plan and variable names from the time audit.
Separate generic identity, time, hashing, catalogue and decoding functions
from those imports. Feed them the paper inventory and a versioned list of
accepted sources. Keep the oxygen-specific publication checks at the input
boundary. Preserve frozen scripts and their original dependencies.

**Two differences matter immediately.**

- Isolated calls to the three revisions' path-selection functions with
  synthetic names reproduced the change from depths plus layers to depths
  only. They also accepted a 0.25° salinity path and a depth-labelled file
  presented as a full source. Those functions check generic grids and
  paths. Later file checks may reject such inputs. Require explicit source
  roles and the variable's permitted grids before any work is admitted.
- At `beea468`, the COG preview stops before submission but expects layers
  and depths. The committed pilot COG runner passes the dry-run flag to a
  submitted worker. The separate [sample staging runner](../scripts/runners/products/run_stage_ocean_downscaling_sample_products.sh)
  at that revision can create logs and submit when `DRY_RUN=yes`. Both
  revised previews now require the same source list and return before
  log creation, conversion or submission.

## Integration order and acceptance checks

### 1. Agree the source list and make preview safe

**Implemented offline.** Run the [fixture checks](../tests/test_paper_delivery.py)
from the repository root with the [planner prerequisites](ocean_pipeline.md).
Use the saved node table and frozen companion checkout. No cluster is needed.

```bash
PAPER_NODE_TABLE="${PAPER_NODE_TABLE:?Set the Step 16 CSV path}" python3 -IB tests/test_paper_delivery.py -v
```

The disposable example pairs whole-window salinity and July salinity
(groups 4 and 103) with a surface height baseline and a whole-period model
count. The four originals yield seven planned slices. Two salinity depths
and one surface field reach the viewer. Depths of 600.001 and 5,000 m stay
in the full NetCDF. The fixtures contain arbitrary bytes. They provide no
scientific validation.

#### Plan a private selection

Use a dedicated curated tree containing only the listed original files
and their parent directories. Supply its absolute, canonical path as
`DELIVERY_ROOT`. Outside that tree, set `DELIVERY_LIST` to the absolute path
of a private single-link JSON file owned by you (mode 0600). Supply its
independently reviewed SHA-256 in `DELIVERY_SHA256`. Do not derive approval
from whatever files discovery finds. The [fixture builder](../tests/test_paper_delivery.py)
shows the complete schema.

- The list has `generation`, `decision` set to `approved_for_offline_planning`
  and a nonempty `sources` array. Each source supplies `variable`, `model`,
  `member`, `scenario`, `window`, `grid` and `period`. Use the paper inventory
  and a single period such as `whole`, `07` or `DJF`. For a baseline set
  model, member and scenario to `baseline`. For an ensemble set model to
  `ensemble` and member to an existing whole-period statistic.
- Include `role` and `native_depths_m`. For `full_depth`, record **all**
  strictly increasing, nonnegative native centres in metres positive down.
  For `surface`, use an empty array. Use paper output `units`, or `1` for
  counts. Include `sha256`, `validation_sha256` and `mask_sha256` in lower
  case. A mask digest is required for counts. Use null for absent masks.
- The planner derives the canonical GLORYS, member or ensemble filename,
  checks every original byte against its pin and rejects extra, missing,
  linked, duplicate or renamed inputs. It trusts the reviewed declarations
  of axes, units, validation and mask identity. It does not decode data,
  authenticate reviewers or open validation reports and masks. A digest
  from a simulation or an unresolved historical comparator cannot qualify
  a scientific source. Corrected oxygen, pH, chlorophyll and current speed
  remain held. Diagnostic `zooc`, retired model branches, layer averages
  and pelagic zones have no delivery route.

After exporting the four input variables, including `PAPER_NODE_TABLE`,
inspect the plan on stdout. Paths for originals, individual NetCDF slices,
GeoTIFFs and Parquet are relative to their respective trees.

```bash
python3 -IB scripts/ocean_pipeline.py delivery --node-table "$PAPER_NODE_TABLE" \
  --source-root "$DELIVERY_ROOT" --source-list "$DELIVERY_LIST" \
  --source-sha256 "$DELIVERY_SHA256"
```

#### Preview the viewer subset

For staging, set `DEPTHS_SOURCE_ROOT` to an isolated raster-only tree of
**all** expected GeoTIFFs. For COGs, set `SOURCE_ROOT` to a separate staged
tree containing exactly the eligible `depths/` paths. Use canonical absolute
paths. Keep manifests and sidecars outside these fixtures. The previews check
paths and nonempty regular files. Decoded raster validation comes later.

```bash
DRY_RUN=yes ./scripts/runners/products/run_stage_ocean_downscaling_sample_products.sh
DRY_RUN=yes ./scripts/runners/products/run_create_cog_sample_products.sh
```

Both previews default to yes. They report the same whole-period 0.05°
viewer paths and derive equal depth and combined row counts. Counts,
monthly and seasonal products never enter this subset. Overrides must
agree with the plan. Mixed trees, retired products and missing evidence
stop the preview. With any `DELIVERY_*` input above, `DRY_RUN=no` is refused.
Without those inputs, explicit `no` still selects the historical submission
code and can submit jobs. Do not use that path for Phase 5.

### 2. Organise originals once and select native depths

**Implemented for local, isolated review.** The [NetCDF checks](../tests/test_paper_netcdf.py)
generate disposable files with packed salinity, a surface field, counts,
wet masks, monthly and seasonal labels. They require NumPy and netCDF4.
Use the same node evidence and companion checkout as the planner.

```bash
PAPER_NODE_TABLE="${PAPER_NODE_TABLE:?Set the Step 16 CSV path}" python3 -IB tests/test_paper_netcdf.py -v
```

For an explicitly selected offline fixture, use the four inputs from
[planning](#plan-a-private-selection). Set `PRIVATE_ATTEMPT` to an unused
absolute directory name inside an existing private parent you own
(mode 0700), outside all input trees. Leave `DRY_RUN` unset. The
`delivery` command remains the read-only preview. Only `netcdf` writes
these copies.

```bash
python3 -IB scripts/ocean_pipeline.py netcdf --node-table "$PAPER_NODE_TABLE" \
  --source-root "$DELIVERY_ROOT" --source-list "$DELIVERY_LIST" \
  --source-sha256 "$DELIVERY_SHA256" --destination "$PRIVATE_ATTEMPT"
```

- The default `--layout curated` accepts baseline, member and whole-period
  ensemble entries. For a separate raw member tree, add `--layout downscaled`
  to both planning and extraction. Point the source root at `downscaled/`.
  The original path `model/member/scenario/variable/grid/window` becomes
  `future/model/member/scenario/variable/window/grid`. Monthly and seasonal
  directories and original basenames survive the mapping.
- For any declared wet masks, also pass `--mask-root "$MASK_ROOT"` to
  extraction. Supply exactly one `<sha256>.nc` per distinct mask digest.
  Each must contain binary `wet` with matching spatial coordinates and no
  time dimension. Counts require the mask, integer support and zero on dry
  cells. Wet zeros remain valid. The upper bound uses recorded ensemble
  size or `valid_max` where supplied and cannot exceed the inventory count.
- `ocean_downscaling_products/` preserves every original byte and depth.
  `ocean_downscaling_products_depths/` contains one byte-identical copy of
  each unbinned surface field and one file per native centre through 600 m
  inclusive for depth fields. The scalar coordinate retains the exact depth
  even though the filename rounds to three decimals. For example, the
  fixture's 0.51234 m centre appears as `depth_0000p512m`. A name collision
  stops the attempt. No averaging, filling or interpolation occurs.
- Readback checks decoded values and missing masks exactly in strips of
  at most 128 rows. It also checks axis order, attributes, units, time
  linkage and decoded dates. The pilot's 0.00002° allowance applies only
  to source grid spacing to accommodate float32 coordinates. Output
  coordinates must match exactly. A linked bounds variable can inherit
  its time axis units only when the resulting dates agree with the window.
  The reader expects a singleton climatology time, Gregorian dates and the
  existing end-day and midpoint convention. Ambiguous or unsupported files
  stop for review. No metadata is repaired.

The final `netcdf-review.json` records the generation, input and output
hashes, original group IDs and relative paths. GeoTIFF, Parquet and viewer
entries still describe planned paths. A failed attempt can retain partial
files. Never consume them or reuse the directory. Use a new name after
review. An offline list hash binds the declared selection. The tool does
not authenticate the scientific review, independently verify its report,
establish cross-node durability or publish products.

For example, the whole-period IPSL salinity selection (group 4) has a
historical comparison target. Its unresolved anomaly bounds and reference
metadata prevent admission. DJF (group 13) remains separately blocked.
Neither a simulated receipt nor an exact historical numerical match grants
release. For an isolated trial select whole only. The existing two-period
graph requires both members before its combined NetCDF stage.

### 3. Generate and check derivatives from the same selection

**Implemented for offline review.** Use the Step 2 directory unchanged.
Keep the same private source list, its independent digest and the saved
node evidence. Set `NETCDF_REVIEW_SHA256` to the `sha256` printed by Step 2
and `PRIVATE_DERIVATIVES` to a new directory name under a private parent
outside that tree. Leave `DRY_RUN` unset. The read-only previews above
remain separate and still expect dedicated raster-only input trees.

```bash
python3 -IB scripts/ocean_pipeline.py derivatives --node-table "$PAPER_NODE_TABLE" \
  --source-list "$DELIVERY_LIST" --source-sha256 "$DELIVERY_SHA256" \
  --netcdf-root "$PRIVATE_ATTEMPT" --review-sha256 "$NETCDF_REVIEW_SHA256" \
  --destination "$PRIVATE_DERIVATIVES"
```

The [format readers and writers](../scripts/lib/paper_formats.py) require
NumPy, netCDF4 and GDAL Python bindings with GeoTIFF, COG and the full COG
validator. The frozen delivery environment includes PyArrow 26.0.1.
The application uses PyArrow directly for ZSTD-compressed Parquet, with
bounded writes and a fresh streaming reader. This avoids the missing OGR
Parquet driver observed in GRIT job 1379250 on hpc-01. Verify the new
path in that environment before a production run.

A local installation without PyArrow can still use GDAL with its Parquet
driver and Arrow stream support. A failed PyArrow import, codec check,
write or read stops the attempt. The derivative review and private
catalogue recipe record the selected engine and version. A change of
engine invalidates reuse of objects from the earlier recipe.

The command rebuilds the selection and viewer paths from the private
list and paper inventory. It compares the full Step 2 review, hashes
every original, slice and supplied mask, and rechecks the slices against
their originals. No original raw tree is needed. Use the following paths
under the new attempt.

| Directory | Contents |
| --- | --- |
| `ocean_downscaling_products_depths_geotiff/` | North-up rasters and `geotiff_manifest.csv` |
| `ocean_downscaling_products_depths_parquet/` | Tables in NetCDF cell order and `parquet_manifest.csv` |
| `ocean_downscaling_sample_products_geotiff/` | Byte-identical eligible copies under `depths/` and two matching indexes under `manifests/` |
| `ocean_downscaling_sample_products_cog/` | The same eligible paths as tiled COGs with nearest-neighbour overviews where needed, plus matching indexes |
| `masks/` | Full, hash-verified copies of declared wet masks when present |

Each manifest records file hashes, source identity, units, period, time
bounds, calendar, native depth or surface label, generation and mask
identity. Resolve the original and slice paths against Step 2 and product
paths against Step 3. A selection with no viewer fields yields header-only
viewer indexes. The final `derivative-review.json` binds all six manifests,
the source list and Step 2 review, local code hashes and software versions.
Keep its printed digest separately. A failed attempt can contain incomplete
files. Never reuse the directory or infer completion from a file count.

#### Encoding and acceptance

- Physical rasters use the existing multiplier of 100 for the currently
  eligible fields. Divide stored integers by the tagged multiplier after
  masking NoData. The encoder rounds ties to even and reserves the lowest
  signed 16-bit or 32-bit code for NoData. Values outside this range stop
  the attempt. Counts use multiplier 1 and must match exactly.
- Require exact expected integer codes and masks. For physical values
  allow half a quantisation step (0.005 in the field units) plus four
  binary64 spacings for arithmetic roundoff. The coordinate allowance
  of 0.00002° applies only to the difference between stored NetCDF centres
  and their regular affine grid. Verify EPSG:4326, orientation and full
  COG structure independently after writing.
- Parquet retains every valid cell, including zero, in source order.
  The columns are `x`, `y`, `depth`, optional `wet` and the field with its
  unit suffix. Surface labels are `surface` or `mixed_layer` for mixed-layer
  thickness. An integer count of zero on a dry cell remains distinguishable
  from zero support on a wet cell. Compare decoded coordinates, values,
  depth, flags and finite-cell counts exactly in batches of up to 65,536
  rows. Read from the original slice before raster rounding.

Run `python3 -IB tests/test_paper_derivatives.py -v` with the node table
exported to exercise [the synthetic checks](../tests/test_paper_derivatives.py).
No catalogue switch, recovery, application change or publication follows.

#### Acceptance checklist

| Output | Required acceptance evidence |
| --- | --- |
| Individual-depth and surface NetCDF | One expected file per selected level or surface field. Compare every decoded slice to the original, including valid zeros. Check time links, bounds and actual units independently. |
| GeoTIFF and Parquet | Feed both from the same checked slices. Verify raster CRS, cell centres, orientation, NoData, scale and decoded pixels. Reconcile table schema, finite-cell coordinates, values and row counts in bounded batches. Require exact masks and counts. Define any rounding allowance from the writer's encoding before testing. |
| Model counts | Preserve integer support, the applicable wet mask and true zero support. Verify bounds against the accepted contributors. Do not average counts or send them to the viewer. |
| Shiny samples and COGs | Stage only eligible whole-period 0.05° native depths and surface fields. Exclude monthly, seasonal, 0.25° and count products. Hash-check staged copies and verify every COG's layout and decoded contents against its NetCDF. Keep provenance beside the catalogue. |

Reconcile source and derivative hashes, unique paths, units, exact depths,
time, scale and NoData in the catalogue and per-format manifests. Rebase
paths and provenance when assembling a release. Both viewer trees must
have the same unique eligible relative paths. Within each tree require
`depths_geotiff_manifest.csv` and `geotiff_manifest.csv` to agree exactly
with the rasters. Derive `EXPECT_DEPTHS_ROWS` and the identical combined
count from the reviewed inventory. Retire fixed historical totals.

Reject layer averages and pelagic zones at every boundary, including
original discovery, filenames (`_layer_`, `_zone_`), NetCDF `depth_bin_*`
attributes, tree names, checkpoints, caches, CSV compatibility exports,
GeoTIFF, Parquet, COG, manifests and viewer staging. Never convert a bin
label into a native depth. CSV remains a separate compatibility route.

### 4. Recover selectively and switch only a complete private catalogue

**Implemented for local, private review.** Run the [catalogue controller](../scripts/lib/paper_catalogue.py)
directly on a complete Step 2 tree. It runs the Step 3 writers and readback
checks itself. It cannot import a loose derivative tree. Choose a new
directory under an owner-only parent outside the inputs. Allow space for
each derivative object, complete release copies and retained history.

```bash
python3 -IB scripts/ocean_pipeline.py catalogue --node-table "$PAPER_NODE_TABLE" \
  --source-list "$DELIVERY_LIST" --source-sha256 "$DELIVERY_SHA256" \
  --netcdf-root "$PRIVATE_ATTEMPT" --review-sha256 "$NETCDF_REVIEW_SHA256" \
  --destination "$PRIVATE_CATALOGUE"
```

Keep the returned release path and `catalogue_sha256` separately. Each
release has its own NetCDF originals, slices, masks, Step 2 review,
derivatives, six CSV manifests and `catalogue.json`. The last file records
the recipe, input pins, source attempts, expected viewer paths and all
file hashes. Read the returned directory or resolve `current` once before
opening any files. Repeatedly following the pointer can mix generations.

#### Refresh or resume

- For a changed source, prepare a new complete Step 2 tree and supply
  its new pins. Keep the catalogue directory. To restrict regeneration,
  append `--select` with the exact `original` path from the reviewed plan,
  once per permitted source. Supply the full inventory even for one change.
  Whole-source fingerprints include the validation decision, original,
  slices, mask, depth and viewer scope, generation, settings, local versions,
  code and frozen environment evidence. Unchanged sources retain their
  object identities. Their manifest rows receive the new list digest.
  Changed unselected sources and orphans stop the refresh. Review a reduced
  inventory separately in a new workspace. No entries are silently removed.
- After interruption repeat the identical command on the same local host.
  One exclusive lock covers the synchronous writer, assembly and switch.
  A sealed source survives a lost return. If a source was never sealed,
  inspect its history and private directory. Only after confirming local
  closure repeat with `--approve-retry ATTEMPT` using the reported ID.
  This consumes one approval for a fresh attempt. Omit it on subsequent
  resumes. No scheduler or recovery authorization is represented here.
- Partial assemblies stay isolated. The controller rebuilds manifests
  from verified objects, checks both releases and input hashes, then
  atomically replaces the private relative symlink. A recorded ready
  release can finish a pending switch or confirm one that already happened.
  Unexpected pointers, damaged history, changes to sealed files or
  conflicting evidence stop processing. Preserve the directory for review.
  Never infer completion from timestamps, file counts or missing records.

Run [the recovery tests](../tests/test_paper_catalogue.py) with
`python3 -IB tests/test_paper_catalogue.py -v` in the same local environment
as Step 3. They exercise actual process exits and lock contention on a
single host. The live interface 3 holds, CPU checks, startup evidence,
terminal accounting and restart approval rules remain separate requirements
for any scheduled controller. Cross-node exclusion, storage durability,
capacity, backup and restore, viewer compatibility and public switching
remain unverified. No migration or public switch follows.

## Later archive migration and rollback

1. Inventory readers, writers, caches, scheduled callers and paths before
   any retirement. Retain the two aggregation runners, four layer/pelagic
   GeoTIFF and Parquet runners, binning worker and shared helper on main
   until dependencies are reconciled. Preserve historical scripts, tests,
   original checksums and `d98bbad` together. Keep them outside the new
   active route.
2. With separate approval, inventory the six historical trees
   `ocean_downscaling_products_{layers,pelagic}{,_geotiff,_parquet}`.
   Include both original sample trees (GeoTIFF and COG), retired subtrees,
   complete mixed manifests, indexes, sidecars and any legacy CSV exports
   actually found. Preserve the matched prior catalogue and viewer version.
   Record original and archive paths, type, link relationships, permissions,
   ownership, generation, bytes and full SHA-256 per file. Mark superseded
   generations explicitly.
3. Build a fresh depth-only catalogue outside discovery roots. Never
   partially refresh a mixed catalogue. Verify capacity, independent backup
   and a restore drill. Test the matching viewer indexes, caches, maps,
   profiles and downloads in isolation before requesting a switch.
4. Only after explicit migration approval and a writer/reader freeze,
   recheck inventories and use an unused archive destination outside
   active roots. Preserve relative paths, verify every archived byte and
   record each reverse mapping. Retain the old generation until verification
   and sign-off. On any discrepancy halt, restore the matched prior paths,
   catalogue, viewer and caches, then recheck hashes and consumer behaviour.
   Never overwrite an occupied destination. Deletion needs a separate decision.

OpenAI Codex prepared the comparison, planner, private NetCDF, derivative
and catalogue steps and checks for Isaac Brito-Morales. Verification used isolated synthetic files.
No pilot export, scientific validation or storage migration was run.
