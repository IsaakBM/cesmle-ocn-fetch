# Group 8 incremental restoration

[The driver](../scripts/tools/oxygen_restore.py) restores one batch per invocation. Only synthetic local runs have been authorized. The separate [full verifier](oxygen_restore_verify.md) checks the final tree. Neither program launches production or modifies the original workspace, archive, checkpoint records or recovery pointers.

## Private site settings

The live preservation, verification and restoration commands require the same
owner-only Group 8 settings file (mode `0600`). Keep it with the operator's
private recovery evidence. Set `OXYGEN_GROUP8_SITE` to its absolute path or
place it beside the scripts as `.oxygen-group8.local.json`. Do not commit it
or include it in release bundles. The file binds the original account, paths,
attempt and filesystem identities. Its exact SHA-256 is pinned in
`oxygen_preserve.py`. A missing or altered record stops live use. Copy the
approved private file separately when staging the tools on an authorized host.
The offline tests use synthetic identities and need no site settings.

## Offline reproduction

Use an existing Python environment with NumPy and netCDF4. From the CESM checkout the local tests used the oxygen observations environment.

```sh
py=../cesmle-ocn-fetch-oxygen-pilot/cache/oxygen_observations/env/bin/python
"$py" -IB scripts/tools/test_oxygen_restore.py -v
"$py" -IB scripts/tools/test_oxygen_restore_verify.py
"$py" -IB scripts/tools/test_oxygen_preserve.py
```

The tests use private temporary trees and the verifier's miniature NetCDF fixtures. The incremental suite substitutes a local scratch parent, space and ACL responses, file sizes, batch assignment and synthetic pins. It exercises the original file counts and the same archive format. Full-size transfers, memory use, permissions, directory locks, links, directory sync and quota behavior on BeeGFS still require live evidence.

## Separate decisions for a future rehearsal

Keep evidence and private logs outside both trees. Confirm the reviewed scripts, installed NetCDF runtime, no competing writer, scratch headroom and quota decision first. The CLI requires explicit acknowledgement of unknown quota. The utility retains a 1 TiB physical reserve, checks available inode counts when reported, and treats all-zero inode counters as unknown. Neither the flag nor physical free space guarantees quota.

| Batch | New payloads | Cumulative files | Review |
|---|---:|---:|---|
| 1 | 53 | 53 | 535,170 metadata bytes only |
| 2 | 7 | 60 | NetCDF up to 100 MiB |
| 3 | 23 | 83 | Above 100 MiB through 1 GiB |
| 4 | 11 | 94 | Above 1 GiB through 5 GiB |
| 5 | 2 | 96 | Above 5 GiB, then complete independent verification |

1. A fresh start creates a random private scratch sibling with a nonblocking directory lock. Capture the attempt ID, root path and inode from stderr. Metadata acceptance checks the pinned manifest and completion marker, archive inventory, modes and identities, 53 SHA-256 matches, original token and pointer, 27 receipts and 38 historical target digests. It inspects scientific file metadata for archive identity and access, without reading scientific payload bytes. Stop for review with `metadata_verified=true`, `content_verified=false` and `checkpoint_reuse=false`.
2. Require exit zero and retain the JSON report separately. The acceptance digest binds the attempt path, manifest, batch, directory inodes and completed file stamps. It is an integrity check. Obtain the operator's approval independently. The next invocation requires the same ID and inode, the next batch number and the preceding acceptance digest. No run proceeds to a later batch automatically.
3. Recheck existing bytes and identities. Copy in order with exclusive private temporaries, using 8 MiB blocks, 32 MiB sync and cache-release windows and 256 MiB memory headroom for large files. Reopen and hash each temporary, link exclusively, remove only its verified temporary name, then rehash the final file. No alternate overwrite path exists.
4. On any failure retain the entire attempt. After review, a resume of the same batch uses the same inputs as before, with the saved ID and inode even for batch 1. Only a contiguous completed prefix and at most one matching next partial are allowed. Every partial byte must match before appending. If both names survive a link interruption, stop for investigation. Never remove one by assumption.
5. Only batch 5 invokes full verification. Require 96 files, 72,538,467,603 bytes, `content_verified=true` and `checkpoint_reuse=false`. Retain the identity report privately. No result permits automatic adoption of restored checkpoints. Cleanup requires a separate decision.
