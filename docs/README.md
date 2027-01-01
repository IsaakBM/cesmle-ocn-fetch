# Reading the ocean data paper repository

**Two active deliverables** are [scientific validation](pipeline_validation_and_release.md)
and [Phase 5 delivery consolidation](phase5_delivery.md). Delivery planning
and offline checks can proceed alongside validation. Each scientific source
still needs acceptance before it can enter a release.

| Question | Read first |
| --- | --- |
| Which variables and sources contribute? | [Selection records](../data/manifests/README.md) and [script map](../scripts/README.md) |
| How are the fields calculated? | [Original methods and runbook](pipeline_reference.md) and [single-model example](cnrm_esm2_1_full_pipeline_runbook.Rmd) |
| What can I check locally? | [Offline plans and interrupted simulations](ocean_pipeline.md) |
| Does the optimized salinity fill preserve the original result? | [Matched coastal benchmark](salinity_benchmark.md) |
| How will one accepted field reach the catalogue and viewer? | [Phase 5 scope, pilot comparison and migration order](phase5_delivery.md) |
| What needs validation? | [Release procedure](pipeline_validation_and_release.md), [lifecycle audit](code_lifecycle_audit_2026-09-12.md) and [naming audit](pipeline_naming_role_audit_2026-09-15.md) |

## Decisions by checkout

These are local review snapshots. Preserve untracked and ignored materials
in each linked worktree independently of the commits.

| Branch and revision | Disposition |
| --- | --- |
| `main` · `2ac961f` | Integration base. Retain the 32 runners and six core workers in place. The original runbook describes site operations and historical delivery as well as current methods. |
| `test/repository-reorganization` · `f53800a` | Keep the experiment separate. One unique commit and 16 behind main at review. Retain its comparisons as independent evidence. Main now has one tested helper for the six historical runners. Avoid importing the older four-runner variant. |
| `codex/oxygen-correction-pilot` · `6fe074f` | Review shared workers, corrected oxygen, ensembles and delivery separately. The 23 additional commits affect 97 paths. Keep recovery independent. Revision `4d3f447` retired the fine and pelagic aggregation pair, four corresponding GeoTIFF/Parquet runners and the binning worker there. Main retains them. Keep `d98bbad` for prior behavior. |

## Integration decisions after the pilot comparison

- Main keeps the selector fixture correction and the missing model step for
  individual-depth selection. The [tests](../tests/test_delivery_selection.py)
  cover root and subtree paths while preserving the bin route. The opt-in
  safeguard checks the exact ten main runner names. Preserve the historical
  reference and its links until the seven retirement destinations are approved.
- The remaining pilot changes to 11 existing and 11 additional safeguards
  depend on time bounds, paired oxygen inputs, batch staging and delivery
  decisions. Reconcile by class and method against the reorganized suites.
  Keep the old commands. Use a fixed pre-change writer revision for scientific
  comparison. A moving HEAD can compare a worker to itself.
- The pilot uses direct input reads and same-device staging. Check equal-size
  in-place edits with full hashes. Test a failure between two final renames
  before claiming pairwise rollback. Keep physical worker fingerprints frozen.
- Both viewer previews now require the reviewed source list and derive
  depth-only counts from it. See the
  [Phase 5 decisions](phase5_delivery.md#what-to-carry-forward) before using a pilot recipe.

## Migration boundaries and reversal

1. **Navigation** preserves the former root guide at [pipeline_reference.md](pipeline_reference.md). Only its preface and relative links differ. The [navigation checks](../tests/test_repository_navigation.py) reconstruct and hash the original, verify bookmarks and check the two root README consumers. To reverse this stage, recover the verified guide from `2ac961f:README.md` after comparing any later edits. Index pages need no path aliases.
2. **Script organization** separates [selection](../scripts/lib/paper_selection.py) from local release checks. The [workflow suites](../tests/README.md) retain the original commands through two entry points in `scripts/tools/`. Keep the cases with the entry points. The release recorder scans `scripts/`, so supply `tests/workflows/` separately when recording a future test bundle. Bash and R share the original report formats. Three audit runners have comment-only changes. The [legacy index](../legacy/README.md) keeps historical paths separate. To reverse this stage, compare newer work first, restore both complete suites and the five audit scripts together from `2ac961f`, and keep the planner with its selection module. Never refresh historical evidence in place.
3. **Deferred** work includes scientific comparison of branch differences, chlorophyll units and masks, pH metadata, vector alignment, delivery depths, cross-node reliability and path-sensitive runner tests. A licensed reproducible sample, independently verified backup and restore, consumer review and an allowlisted publication copy precede any removal or public release.

The ignored infographic renderer reads the root guide and source defaults.
Rendering again would record a new README digest. Keep the original figures
and evidence together. Site paths, histories and operational records require
separate review before sharing.
