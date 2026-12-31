#!/usr/bin/env python3
# ==============================================================================
#  Exercise read-only restoration verification with disposable miniature data
#
#  This code was created for Isaac Brito-Morales (ibrito@conservation.org)
#  SPDX-License-Identifier: MIT
#  No guarantees of correctness. No live inputs or recovery entry points.
#
#  python3 -IB scripts/tools/test_oxygen_restore_verify.py -v
#  Requires netCDF4 and NumPy. Build a synthetic group and archive in a private
#  temporary directory, check valid and damaged copies and remove fixtures.
# ==============================================================================

"""Use the real preservation protocol with synthetic historical identities."""

from contextlib import ExitStack, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import netCDF4 as nc

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oxygen_restore_verify as verifier
from test_oxygen_preserve import receipt, rights, space

p = verifier.p
SHAPE = (1, 2, 3, 4)


# ==============================================================================
#  1. Generate small compressed files and receipts independently of the verifier
# ==============================================================================

def scientific_file(path, key):
    path.parent.mkdir(parents=True)
    wet = key == "wet"
    delta = key in ("native", "quarter")
    with nc.Dataset(path, "w") as ds:
        axes = ("time", "depth", "lat", "lon")
        for axis, length in zip(axes, SHAPE):
            if wet and axis == "time":
                continue
            ds.createDimension(axis, length)
            ds.createVariable(axis, "f4", (axis,))[:] = range(length)
        fields = [key] if key in ("wet", "model_count") else ["o2"]
        if key in ("native", "quarter", "raw", "fine", "coarse"):
            fields.append("o2_model_historical" if delta else "o2_fractional_applied")
        for name in fields:
            var = ds.createVariable(name, "f4", axes[1:] if wet else axes, zlib=True)
            var.units = ("mol m-3" if delta else "mmol m-3") if name.startswith("o2") else "1"
            var[:] = 1


def group(work, state):
    context = "synthetic context"
    (work / ".ready").write_bytes(b"synthetic token")
    (state / "pilot.lock").touch()
    logs = state / "attempt-synthetic"
    for i in range(22):
        path = logs / p.MODELS[i % 5] / f"{i}.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"offline")

    def stage(parent, name, keys, dependency):
        results = {}
        for key in keys:
            path = parent / key / "sample.nc"
            scientific_file(path, key)
            stamp = [999] + p.stamp(path.stat())[:4]
            results[key] = [path.name, [stamp, p.sha(path.read_bytes())]]
        row = dict(outputs=results, context=p.sha(p.encode(dependency)))
        receipt(parent / (name + ".json"), row)
        return row, {key: entry[1] for key, entry in results.items()}

    members, targets = {}, {}
    for model in p.MODELS:
        raw, previous = {}, {}
        for name, keys in (("delta", ["native", "quarter"]), ("addition", ["fine"]),
                           ("remap", ["raw"]), ("restore", ["coarse"])):
            previous, outputs = stage(work / model, name, keys, previous)
            raw.update(outputs)
        _, release = stage(work / model / "release", "provenance", ["fine", "coarse"],
                           [context, model, raw])
        for key in ("native", "quarter"):
            targets[model + "/" + key] = raw[key][1]
        for key, grid in p.GRIDS.items():
            members[model, grid] = release[key]
            targets[model + "/" + key] = targets[model + "/" + grid] = release[key][1]
    for grid in p.GRIDS.values():
        _, stats = stage(work / grid, "ensemble", ["model_count", "model_mean", "model_sd", "wet"],
                         [context, grid, {m: members[m, grid] for m in p.MODELS}])
        targets.update({grid + "/" + key: fp[1] for key, fp in stats.items()})
    return {
        "intent.json": receipt(state / "intent.json", dict(context=context)),
        "workspace.json": receipt(state / "workspace.json", dict(context=context, path=str(work),
                                  inode=work.stat().st_ino, token="synthetic token")),
        "validated.json": receipt(state / "validated.json", dict(
            job="1368228", code=p.REFERENCE, group=["ssp585", "2090-2100", ""], outputs=targets)),
    }


class Restoration(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        base = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        work, state, archive = [base / name for name in ("original", "state", "archive")]
        for path in (work, state, archive):
            path.mkdir(mode=0o700)
        pins = group(work, state)
        total = sum(f.stat().st_size for root in (work, state) for f in root.rglob("*") if f.is_file())
        stack.enter_context(patch.multiple(p, WORK=work, STATE=state, ARCHIVE=archive,
                                           WORK_INODE=work.stat().st_ino, PINS=pins, LOG_DIR="attempt-synthetic",
                                           SOURCE_BYTES=total, BATCH_COUNTS=[53, 43, 0, 0, 0]))
        self.acl = stack.enter_context(patch.object(os, "getxattr", create=True,
                                                   return_value=rights(0x120080)))
        with patch.object(p, "check_site"), patch.object(os, "statvfs", return_value=space()), \
                redirect_stdout(io.StringIO()):
            token, manifest = p.preserve(1)
            p.preserve(2, token, manifest)
        self.archive = archive / ("oxygen-preservation-1368228-" + token)
        self.plan = json.loads((self.archive / "manifest.json").read_bytes())
        self.copy = base / ".oxygen-restore-synthetic"
        self.copy.mkdir(mode=0o700)
        for name in ("workspace", "recovery-state"):
            shutil.copytree(self.archive / name, self.copy / name)
        stamps = {n: p.stamp((self.archive / n).lstat()) for n in self.plan["files"]}
        stack.enter_context(patch.multiple(
            verifier, ARCHIVE=self.archive, TOKEN=token, ARCHIVE_INODE=self.archive.stat().st_ino,
            MANIFEST=manifest, MARKER=p.sha((self.archive / "COMPLETE.json").read_bytes()),
            ARCHIVE_STAMPS=p.sha(p.encode(stamps)), SHAPES=dict.fromkeys(verifier.SHAPES, SHAPE)))
        self.sample = self.copy / "workspace" / p.MODELS[0] / "fine/sample.nc"
        self.relative = str(self.sample.relative_to(self.copy))

        # A historical pointer must never be followed, even when its target is gone.

        work.rename(base / "offline")
        state.rename(base / "offline-state")

    def metadata(self):
        return {name: (self.copy / name).read_bytes() for name in self.plan["files"]
                if not name.endswith(".nc")}


    # ==========================================================================
    #  2. Verify archive integrity, isolation and historical identity rejection
    # ==========================================================================

    def test_verified_content_is_read_only_and_never_resumable(self):
        before = verifier.snapshot(self.copy, False), verifier.snapshot(self.archive, True)
        with patch.object(verifier, "readable", wraps=verifier.readable) as decode:
            result = verifier.verify(self.copy)
        self.assertEqual(decode.call_count, 43)
        self.assertEqual([result[k] for k in ("files", "netcdf", "receipts", "targets")],
                         [96, 43, 27, 38])
        self.assertTrue(result["content_verified"])
        self.assertFalse(result["checkpoint_reuse"])
        self.assertEqual(result["restored_identities"], before[0])
        self.assertEqual(before, (verifier.snapshot(self.copy, False),
                                  verifier.snapshot(self.archive, True)))

    def test_archive_or_operational_root_cannot_be_the_rehearsal(self):
        for path in (self.archive, p.WORK, p.STATE):
            with self.assertRaisesRegex(ValueError, "separate private"):
                verifier.verify(path)

    def test_damaged_control_files(self):
        for name in ("manifest.json", "COMPLETE.json"):
            path = self.archive / name
            data = path.read_bytes()
            path.write_bytes(data + b" ")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                verifier.verify(self.copy)
            path.write_bytes(data)

    def test_same_size_corruption_stops_before_decode(self):
        raw = self.sample.read_bytes()
        self.sample.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
        with patch.object(verifier, "readable") as decode, self.assertRaisesRegex(ValueError, "SHA-256"):
            verifier.verify(self.copy)
        decode.assert_not_called()

    def test_archive_change(self):
        (self.archive / self.relative).write_bytes(b"damaged")
        with self.assertRaisesRegex(ValueError, "archive identities"):
            verifier.verify(self.copy)

    def test_unexpected_partial_and_missing_member(self):
        extra = self.copy / "unfinished.part"
        extra.touch(mode=0o600)
        with self.assertRaisesRegex(ValueError, "tree contents"):
            verifier.verify(self.copy)
        extra.unlink()
        self.sample.unlink()
        with self.assertRaisesRegex(ValueError, "tree contents"):
            verifier.verify(self.copy)

    def test_unsafe_permissions_and_acl(self):
        self.copy.chmod(0o750)
        with self.assertRaisesRegex(ValueError, "Unsafe entry"):
            verifier.verify(self.copy)
        self.copy.chmod(0o700)
        self.acl.return_value = rights(0x1200e7)
        with self.assertRaisesRegex(ValueError, "Non-owner"):
            verifier.verify(self.copy)

    def test_links_are_not_restores(self):
        self.sample.unlink()
        source = self.archive / self.relative
        self.sample.symlink_to(source)
        with self.assertRaisesRegex(ValueError, "Unsafe entry"):
            verifier.verify(self.copy)
        self.sample.unlink()
        os.link(source, self.sample)
        with self.assertRaisesRegex(ValueError, "Unsafe entry"):
            verifier.verify(self.copy)

    def test_reused_identity_is_rejected(self):
        real = verifier.snapshot

        def reused(root, archive):
            entries = real(root, archive)
            if not archive:
                entries[name][1] = inode
            return entries

        for name, inode in (("workspace", p.WORK_INODE), (self.relative, self.plan["files"][self.relative][0])):
            with self.subTest(name=name), patch.object(verifier, "snapshot", reused):
                with self.assertRaisesRegex(ValueError, "reused"):
                    verifier.verify(self.copy)

    def test_change_during_readback(self):
        def changed(path):
            if path == self.sample:
                path.touch()

        with patch.object(verifier, "readable", changed), self.assertRaisesRegex(ValueError, "Unstable"):
            verifier.verify(self.copy)


    # ==========================================================================
    #  3. Exercise failures beyond byte comparison with synthetic evidence
    # ==========================================================================

    def test_resealed_broken_dependency(self):
        records = self.metadata()
        name = "workspace/" + p.MODELS[0] + "/addition.json"
        row = json.loads(records[name])["record"]
        row["context"] = "wrong"
        records[name] = p.encode(dict(record=row, sha256=p.sha(p.encode(row))))
        with self.assertRaisesRegex(ValueError, "Dependency"):
            verifier.history(self.plan, records)

    def test_changed_historical_fingerprint(self):
        self.plan["files"][self.relative][0] = self.sample.stat().st_ino
        with self.assertRaisesRegex(ValueError, "Historical fingerprint"):
            verifier.history(self.plan, self.metadata())

    def test_invalid_ready_token(self):
        records = self.metadata()
        records["workspace/.ready"] = b"new token"
        with self.assertRaisesRegex(ValueError, "Historical pointer"):
            verifier.history(self.plan, records)

    def test_resealed_wrong_target_digest(self):
        records = self.metadata()
        name = "recovery-state/validated.json"
        row = json.loads(records[name])["record"]
        row["outputs"]["0p05/model_mean"] = "0" * 64
        records[name] = p.encode(dict(record=row, sha256=p.sha(p.encode(row))))
        with self.assertRaisesRegex(ValueError, "Incomplete validation chain"):
            verifier.history(self.plan, records)

    def test_last_layer_is_decoded(self):
        with nc.Dataset(self.sample, "r+") as ds:
            ds["o2_fractional_applied"][0, -1, -1, -1] = 2
        with self.assertRaisesRegex(ValueError, "Invalid flag"):
            verifier.readable(self.sample)

    def test_unreadable_netcdf(self):
        self.sample.write_bytes(b"no NetCDF here")
        with self.assertRaises(OSError):
            verifier.readable(self.sample)

    def test_invalid_ensemble_count(self):
        path = self.copy / "workspace/0p05/model_count/sample.nc"
        with nc.Dataset(path, "r+") as ds:
            ds["model_count"][0, -1, -1, -1] = 6
        with self.assertRaisesRegex(ValueError, "Invalid count"):
            verifier.readable(path)

    def test_memory_pressure_stops_readback(self):
        with patch.object(p, "CACHE_WINDOW", 1), patch.object(
                p, "check_memory", side_effect=ValueError("low memory")):
            with self.assertRaisesRegex(ValueError, "low memory"):
                verifier.readable(self.sample)


if __name__ == "__main__":
    unittest.main()
