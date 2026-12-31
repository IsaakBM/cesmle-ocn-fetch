# Group 8 restoration verifier

The verifier reads a completed SB5 archive and a separately prepared, private rehearsal on scratch. It never copies, deletes, repairs, publishes or resumes anything. Live use and cleanup require separate approval. The original workspace, recovery pointers and production catalogue are outside the two input trees.

## Offline checks

Run from the main repository with an existing Python environment containing NumPy and netCDF4. The local test environment used was the oxygen pilot's existing observations environment.

```sh
py=../cesmle-ocn-fetch-oxygen-pilot/cache/oxygen_observations/env/bin/python
"$py" -IB scripts/tools/test_oxygen_restore_verify.py -v
"$py" -IB scripts/tools/test_oxygen_preserve.py
```

Tests build a tiny compressed NetCDF group in temporary storage, run the preservation utility and copy only the synthetic payload to a private rehearsal tree. Test-only substitutions cover site checks, NFS ACL responses, space, grid sizes, file sizes, batch counts and identity pins. The original synthetic paths are unavailable during verification. No remote connection or operational controller is required.

## Acceptance and evidence

- The fixed archive attempt, manifest, completion marker and final 96 archive file identities must match the completed preservation run. Require 72,538,467,603 payload bytes, 63 directories and exactly the expected relative names. Keep the lock, manifest and completion marker on the archive side only.
- The rehearsal must be an existing owner-only scratch sibling named `.oxygen-restore-<unique suffix>` with only `workspace/` and `recovery-state/`. Require owner-only directories and files, no links or partials, stable identities, distinct workspace inodes and SHA-256 equality to the pinned manifest on both sides. Reject unexpected NFSv4 grants on the archive.
- Check historical records against the original identities recorded in the manifest. Reconstruct the 25 model receipts, two ensemble receipts and 38 validated target hashes. The original pointer and token remain inert evidence. Never follow the saved pointer or write new identities into receipts.
- Reopen all 43 restored NetCDF files and decode the expected fields across all depths in row slices. Check grid shapes, axes, units, masks, flags and count ranges as applicable. This measures readability of the pinned bytes. It does not recompute scientific equivalence, validate original production products or test recovery execution.

A successful run prints one private JSON report to stdout with `content_verified=true` and `checkpoint_reuse=false`. The identity arrays record device, inode, bytes, mtime and ctime in nanoseconds, mode, uid and gid in that order. Keep the report outside both trees. A failure requires review with the rehearsal left intact. No successful result authorizes checkpoint migration or product replacement.

The offline suite does not establish live access rights, quota, full-size decode memory or network filesystem behavior. A future rehearsal must check capacity, permissions and the available NetCDF runtime before copying data. Keep the rehearsal isolated from discovery throughout.
