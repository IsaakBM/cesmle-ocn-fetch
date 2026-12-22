# Phase 5 NetCDF read failure in GRIT job 1366634

## Finding

The first case was IPSL-CM6A-LR, SSP2-4.5, July 2050–2060. The allocation on hpc-01 ended at 03:44:49 UTC on 22 December 2026 after 4 h 22 min 48 s with exit code `1:0`. Slurm reported 74.68 GiB peak RSS against 512 GiB allocated. At the beginning of the candidate addition, the scratch check found 5,292,905,463,808 bytes free and required 93,704,458,240. There was no reported out-of-memory kill, time limit, missing file or disk-full error.

The reference (`e2641ae`) finished both resolutions and passed its input recheck. The candidate (`b77b7d7`) finished the delta and wrote its private 0.05° file. Both workers reported 347,790,758 fractional applications and 463,245 cells without a donor. All nine diagnostics used by the pilot agreed. No case passed the full array comparison. Neither candidate downscaled grid reached publication, and production was outside the pilot.

The two variants used identical `oxygen_transfer.py` files. All eight package hashes matched the manifest. The manifest SHA-256 was `b19791c0f960fda0e5f57386eabafe2302cc2c97b5e7a31bd49c70451bdf1b6e`. The diagnostic log is `/home/ibrito/oxygen-phase5-b77b7d7.Dw3b95FV/run-1366634/case-0/candidate/addition.log`, lines 112–187.

## Failure location

1. CDO completed the final distance-weighted remap and returned control to the shell.
2. The worker opened the private fine product read-only and the temporary coarse remap for updates. It used the native oxygen field to establish which coincident centres should count as supported. This prevents values spreading into dry or unsupported cells.
3. The first exception was a NetCDF data read at `oxygen_transfer.py:125`, inside `values(source["o2"], key)`. At this point the source was the candidate fine-grid output on BeeGFS. The read did not target the SB5 hindcast or the original climatology. A second HDF error occurred on closing a dataset during exception handling. The log does not identify which handle failed to close.
4. The failed case workspace was cleaned up. The files, failing depth and low-level error stack are unavailable. The [NetCDF error list](https://docs.unidata.ucar.edu/netcdf-c/current/nc-error-codes.html) identifies this as an HDF5-layer failure. It does not distinguish a transient storage problem from persistent chunk damage or a library problem. See also [HDF5 error handling](https://support.hdfgroup.org/documentation/hdf5/latest/_h5_e__u_g.html). Attribution to BeeGFS, node failure or the optimization is unproven.

## Offline experiment

Run `python3 -B scripts/tools/oxygen_pilot/investigate_phase5_hdf.py` from the oxygen checkout. It needs the Phase 5 test dependencies, Python 3.11+, and h5py. All fixtures and modifications are confined to a temporary directory. No cluster access is needed. The experiment packages the pinned workers, runs a tiny July pair and executes the candidate's embedded metadata restoration in a separate process on fresh copies of the CDO intermediate.

- A simulated second-layer read error left a partial output. Replaying restoration from the untouched remap and unchanged fine input passed the existing fine and coarse comparisons against the reference.
- Damaging a compressed oxygen chunk reproduced the HDF error at the same read on two fresh attempts. The file length, inode and modification time were preserved, but the content digest changed. This is an example of a possible cause, not evidence of corruption in the GRIT file.
- The tests also rejected a lost supported centre, negative oxygen, altered time bounds, changed concentrations, flag changes and mask changes.

All four tests passed locally. Local netCDF4-Python, netCDF-C and HDF5 were 1.7.6, 4.10.1 and 2.3.0 respectively. The read-only GRIT login session was on hpc-08 and reported 1.6.5, 4.9.2 and 1.10.10. The failing job did not log its complete library stack. The test exercises recovery semantics on a small local filesystem. It cannot establish the global failure rate or GRIT performance.

## Recommended pilot change

Keep the original scientific code and safeguards. Apply the same recovery procedure to both variants in the pilot. Record any retry separately and keep recovered timings out of clean performance comparisons.

1. Log the actual runtime versions, host, file identities, variable, layer and operation. Identify each file on open, read, sync and close. Preserve the first exception independently of any close error. On failure, log file statistics and a separate fresh-process read diagnostic before temporary cleanup.
2. Hash the closed private fine file before CDO and the closed, unmodified coarse remap immediately after CDO. Use streaming hashes and check file identity across reads. Preserve the original remap. Restore in a separate disposable copy because the routine writes flags and masks one layer at a time. A hard link would share the same bytes.
3. Allow at most one fresh-process replay of the final restore for an isolated HDF read failure. Require unchanged inputs, full successful decoding of both oxygen and flags, and matching hashes against the originals before and after recovery. If any check fails, abort. A second failure, an independent write, sync or close failure, or any scientific validation error must stop the case. Never publish a partial file, convert an unreadable value to missing or disable locking. The existing SB5 stat retries do not cover this failure.
4. Require successful close and independent reopen, then retain all existing mask, flag, coordinate, source, calendar, bounds, diagnostic and exact per-layer comparison checks. If step 3 cannot establish clean recovery, retain compact diagnostics instead of large unbounded scratch files.
5. Test only the first July pair in isolation before another six-case performance trial. No performance conclusion or production replacement follows from job 1366634.
