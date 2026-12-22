# Phase 5 oxygen equivalence and performance pilot

The local pilot targets hpc-01 and excludes hpc-11 and hpc-17 in Slurm and at runtime. Use a fresh package for the first run. The reference is the corrected worker at `e2641ae`. The candidate is a snapshot of the oxygen worktree, including local edits on top of `b77b7d7`. The package hashes identify the exact files tested. These changes have only been tested locally.

The candidate writes compressed fine-grid oxygen and flags one time and depth per chunk, with tiles of up to 90 × 1,440 cells. It shares coastal donor searches between historical oxygen and the paired change only when their finite masks agree. The reductions, traversal order, shallow copying, transfer formula, support rules and time conventions are preserved. The stage boundaries below apply to the isolated pilot.

## Recovery from job 1366348

The reference finished the first July addition, then its post-calculation stat of the hindcast returned ENOENT. The original logs are in `/home/ibrito/oxygen-phase5-b77b7d7.tyNTUlpJ`. The new preflight matched all 20 original input records. A GRIT check on hpc-08 showed that /home/SB5 uses NFS with a 600-second automount timeout. Mount expiry during local computation is plausible. The cause on hpc-11 remains unconfirmed.

The driver holds the input directory open during the run. The driver and both packaged batch loops retry only SB5 metadata lookups after ENOENT, ESTALE, EIO or ETIMEDOUT. Delays are 1, 2, 4 and 8 seconds. Each failure and recovery is logged. A fifth failure aborts the job. Both loops compare device, inode, size and nanosecond modification time against the original signature. Changed inputs, scientific errors and comparison failures still stop execution. These safeguards apply only to this pilot.

## Scratch and node history

Job 1366449 on hpc-11 exited with signal 53 before producing pilot logs. Job 1366547 launched on hpc-01 and completed the native July delta. After remapping, the reference could no longer open its staged future.nc under `/dev/shm`. A separate output lock directory was also missing. Taking the entire case directory out of reach reproduced both errors locally. The cause on the compute node remains unconfirmed. The failed run's logs are under `/home/ibrito/oxygen-phase5-b77b7d7.AFIxQ7gy`.

On 21 December 2026, SB5 checks timed out on hpc-17 while hpc-08 reported 41 TiB free on SB5. BeeGFS reported 4.8 TiB free across the filesystem. Per-user quota information was unavailable. Leave earlier climatology caches and working directories alone. They are outside the pilot directory.

## Scope

Every case runs the paired delta and downscaling workers for 50 depths, with distance-weighted remapping from 1° to 0.25°, bilinear remapping to 0.05° and a final distance-weighted remap to 0.25°. The baseline is the 2006–2014 biogeochemical hindcast on the GLORYS coastal grid with the corresponding thetao wet mask. Model history and change come from matching climatologies. No production delta or downscaled output is reused.

| Order | Model | Scenario | Window | Period | First worker |
|---|---|---|---|---|---|
| 1 | IPSL-CM6A-LR | SSP2-4.5 | 2050–2060 | July | Reference |
| 2 | UKESM1-0-LL | SSP5-8.5 | 2090–2100 | DJF | Candidate |
| 3 | CNRM-ESM2-1 | SSP1-2.6 | 2050–2060 | February | Reference |
| 4 | MPI-ESM1-2-HR | SSP2-4.5 | 2030–2040 | DJF | Candidate |
| 5 | MPI-ESM1-2-LR | SSP5-8.5 | 2090–2100 | Whole window | Reference |
| 6 | IPSL-CM6A-LR | SSP2-4.5 | 2050–2060 | July | Candidate |

July repeats the oxygen case from array 1365180 in both orders. February ends on a leap day. DJF includes the preceding December. Because the cases mix scenarios, periods and windows, the pilot never combines them into an ensemble. The existing local ensemble tests cover all periods. A full production rebuild is separate.

## Isolation and verification

The package has nine files. The launcher, driver and checkpoint helper are common to both variants. Each variant has two shell workers and the oxygen module. Packaging applies the same single-period selector, SB5 stat safeguards and fine-read error identification to both variants. Preflight checks NetCDF headers, coordinates, dates, units and file identities. It hashes the full contents of all 20 inputs, including the grids, and all nine packaged files. Keep the preflight SHA-256 separately. This inventory reads large files.

The job requests one node, two CPUs, 512 GiB and 48 hours. It checks the user queue, ownership, permissions, BeeGFS mount and 224 GiB free under `/home/hpc-scratch/$USER` before execution and each pair. It locks the private package against simultaneous writers. Each pair uses its own private scratch directory, tested with a write, rename and read. The two variants run sequentially. No production outputs are written. There is no submission loop.

## Restarting a case

Each variant records four stages in order.

1. Generate the paired native and 0.25° deltas.
2. Apply the change and write the supported 0.05° product.
3. Run the original CDO remap to 0.25° and keep the raw file untouched.
4. Restore support, flags and time metadata in a separate copy using that variant’s original restoration and validation code.

After closing the files, the pilot reopens them and decodes every layer. It records a stage only after validation, upstream checks and hashing. A stage receipt binds its outputs to the input signatures, package, case, variant and preceding stages. Partial attempts never qualify. The raw remap is intermediate and may still contain interpolated flags. Only the restored product can pass final comparison.

For an interrupted run, retain the private package, original manifest and scratch directory. A new allocation with a new job ID and the same verified package automatically checks the inventory, the workspace identity and the receipts. It rehashes and revalidates saved files before using them. Look for `[RESUME]` and `[CHECKPOINT]` in the log. Changed inputs, code, receipt contents or files stop reuse. Never edit a receipt to bypass a failure. Older packages, including [job 1366634](oxygen_phase5_hdf.md), lack these checkpoints.

Only an isolated HDF read error on fine oxygen during restoration with clean file closes qualifies for one replay. The pilot checks input identities, rehashes the completed stages and fully decodes the fine and raw files before a fresh process starts with another copy. An independent close or write failure, invalid data or a second error stops recovery. A persisted retry record limits replays across allocations. A blocked attempt needs investigation before a fresh run. This preserves the original evidence without assuming a cause for the GRIT error.

A passed comparison and final input checks produce `checkpoints/case-<index>/passed.json` before the pilot removes that pair’s verified private workspace. Future allocations reuse the recorded comparison with its original job ID. A failed pair can retain large files on scratch. Check capacity before resuming and keep reusable climatology caches separate.

## Read-only checks

From the private directory, these checks only read data.

```bash
set -euo pipefail
cd "${PHASE5_PACKAGE:?Set the fresh package path}"
: "${PHASE5_PREFLIGHT_SHA256:?Set the verified manifest digest}"
printf '%s  preflight.json\n' "$PHASE5_PREFLIGHT_SHA256" | sha256sum -c -
OPENBLAS_NUM_THREADS=1 python3 -B phase5.py | cmp preflight.json -
df -hT "$HOME" "/home/hpc-scratch/$USER" /home/SB5
sinfo -N -p grit_nodes -n hpc-01.grit.ucsb.edu -o '%N %t %C %m %e'
squeue -rh -u "$(id -un)" -o '%i|%j|%T|%N'
```

The default Python invocation reads and hashes the inputs and requires the user queue to be free of science jobs. The scheduler may assign SSH sessions to different hosts. The exclusions apply to the pilot allocation.

## Review

Require a successful Slurm exit, a matching `run-<job>/COMPLETE`, six passing cases and 24 paired file checks. The driver compares the native and remapped oxygen changes and historical references, both downscaled oxygen fields, fractional flags, masks, coordinates, scientific variable attributes and fill diagnostics. It checks each product's decoded dates separately to allow intentional time metadata corrections. The candidate must have canonical bounds and no detached aliases. A mismatch stops the pilot.

`run-<job>/summary.json` reports stage wall times, worker resource metrics where available and file sizes. Review `original_job`, `reused`, `recovered`, `clean_timing` and `timed_cases`. The aggregate includes only pairs with no reused stages or restore replay. A previously completed clean pair retains its original timing. Stage times exclude separate checkpoint and comparison work. Assess total job time and the repeated July order effect separately before drawing conclusions about performance.

## Offline checks

From the oxygen checkout with Bash 5, CDO, rsync, Git, NumPy, netCDF4 and h5py available, run the following in a subshell.

```bash
(cd scripts/tools/oxygen_pilot && python3 -B -m unittest -v test_phase5 test_phase5_restart investigate_phase5_hdf)
```

The tests cover the six synthetic pairs, donor equivalence, an uninterrupted reference worker, interrupted runs, HDF faults, changed inputs, damaged checkpoints, dates, flags, queue guards and workspace safety. These fixtures cannot establish global performance or shared filesystem reliability.

To recreate the bundle locally, use `python3 -B scripts/tools/oxygen_pilot/phase5.py --package NEW_DIRECTORY` with a new directory name. The driver needs the reference Git object and the current worktree. Recheck the files and inventory for any new deployment.
