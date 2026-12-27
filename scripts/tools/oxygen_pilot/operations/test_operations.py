#!/usr/bin/env python3
# ==============================================================================
#  Offline tests for the oxygen release and diagnostic tools
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Test operator safeguards without contacting a scheduler
#    - Exercise time repairs, chlorophyll masks and export verification
#    - Use small synthetic inputs and retain all outputs in temporary folders
#
#  Usage
#    python3 -B scripts/tools/oxygen_pilot/operations/test_operations.py -v
# ==============================================================================

"""No scheduler, SSH, downloads or production files."""

from pathlib import Path
from types import SimpleNamespace
from contextlib import redirect_stdout
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

import netCDF4 as nc
import numpy as np

import common as c
import chlorophyll as chl
import exports
import figures
import manage
import time_audit as dates
from test_phase5 import fixture


class Sandbox(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.group = c.b.GROUPS[8]


# ==============================================================================
# No automatic submission or assumed availability
# ==============================================================================


class Controls(Sandbox):
    def test_select(self):
        self.assertEqual(c.indices("1,4-5,1"), [1, 4, 5])
        for text in ("", "1;foo", "-1", "0-153", "9-8", "8%2"):
            with self.assertRaises(ValueError):
                c.indices(text)
        for selected, slots, apply in (
            ([1], 3, True),
            ([1, 2], 1, False),
            (list(range(13)), 2, True),
        ):
            with self.assertRaises(ValueError):
                manage.request(selected, slots, apply)

    def test_preview(self):
        with (
            patch.object(manage, "health", side_effect=AssertionError),
            patch("subprocess.run", side_effect=AssertionError),
        ):
            with (
                redirect_stdout(io.StringIO()) as log,
                patch("sys.argv", ["manage", "submit", "8"]),
            ):
                manage.main()
            self.assertNotIn("--apply", log.getvalue())

    def test_health_blocks(self):
        with (
            patch.object(manage, "STATE", self.root / "state"),
            patch.object(manage, "health", side_effect=TimeoutError),
            patch("subprocess.run", side_effect=AssertionError),
        ):
            with (
                patch("sys.argv", ["manage", "submit", "8", "--submit", "--reviewed"]),
                self.assertRaises(TimeoutError),
            ):
                manage.main()

    def test_sb5_automount_requires_one_active_nfs_volume(self):
        path = c.p.SB5 / "downscaled"
        for result in ("nfs", "nfs4", "autofs\nnfs", "autofs\nnfs4"):
            with self.subTest(result=result), patch.object(c.p, "command", side_effect=["", result]):
                c.r.check_sb5_mount(path)
        for result in ("", "autofs", "ext4", "autofs\next4", "nfs4\next4", "notnfs", "nfs\nnfs4"):
            with self.subTest(result=result), patch.object(c.p, "command", side_effect=["", result]):
                with self.assertRaisesRegex(ValueError, "SB5 NFS"):
                    c.r.check_sb5_mount(path)
        with patch.object(c.p, "command", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                c.r.check_sb5_mount(path)

    def test_storage_scales_with_slots(self):
        scratch = self.root / "scratch"
        free = {scratch: 896 * c.p.GIB, c.p.SB5: 129 * c.p.GIB}

        def command(program, *args):
            return "nfs4" if program == "findmnt" else "test"

        def usage(path):
            return SimpleNamespace(free=free[path])

        with (
            patch.object(c.p, "command", side_effect=command),
            patch.object(c.p, "scratch_root", return_value=scratch),
            patch.object(shutil, "disk_usage", side_effect=usage),
            redirect_stdout(io.StringIO()),
        ):
            manage.check_storage(4)
            free[scratch] -= 1
            with self.assertRaisesRegex(ValueError, "BeeGFS"):
                manage.check_storage(4)
            manage.check_storage(3)
            free[scratch] += 1
            free[c.p.SB5] = 128 * c.p.GIB
            with self.assertRaisesRegex(ValueError, "SB5 free"):
                manage.check_storage(4)

    def test_trial_histogram(self):
        data = {
            "coverage": {
                g: [dict(depth=1.0, wet=10, counts=[0, 1, 2, 3, 4, 0]) for k in range(50)]
                for g in c.b.GRIDS
            }
        }
        c.check_coverage(data)
        data["coverage"]["0p05"][-1]["wet"] = 11
        with self.assertRaises(ValueError):
            c.check_coverage(data)

    def test_plan(self):
        for i in range(153):
            self.assertEqual(len(exports.sources(i)), 16)
        self.assertNotIn("cog", exports.formats("0p05/model_count", "depths", ""))
        self.assertNotIn("viewer", exports.formats("0p05/model_mean", "depths", "DJF"))
        self.assertEqual(exports.FAMILIES, ("depths", "bydepth"))
        for retired in ("layers", "pelagic"):
            with self.assertRaises(ValueError):
                exports.formats("0p05/model_mean", retired, "")


# ==============================================================================
# Header checks and candidate-only repair
# ==============================================================================


class Headers(Sandbox):
    def test_expected(self):
        self.assertEqual(len(list(dates.folders(self.root, c.VARIABLES))), (10 * 13 + 8) * 18)
        with self.assertRaises(ValueError):
            dates.scan(self.root, self.root, ["o2"])

    def test_scan(self):
        for label in c.b.PERIODS:
            path = Path("test_" + c.p.tag(label) + "2090-2100.nc")
            self.assertEqual(dates.label(path), label)
        with self.assertRaises(ValueError):
            dates.label(Path("x_season_02_2090-2100.nc"))
        directory = self.root / "output"
        self.assertEqual(next(dates.scan_folder(directory, "2090-2100", ["02"]))[2], "ABSENT_PATH")
        directory.mkdir()
        self.assertEqual(next(dates.scan_folder(directory, "2090-2100", ["02"]))[2], "NO_FILE")
        for n in ("a", "b"):
            (directory / (n + "_month_02_2090-2100.nc")).touch()
        self.assertEqual(next(dates.scan_folder(directory, "2090-2100", ["02"]))[2], "DUPLICATE")

    def test_repair(self):
        paths = fixture(self.root, (c.UK, *self.group[:2], "DJF"))
        path = paths["future"]
        ref = path.with_name("other_" + path.name)
        shutil.copyfile(path, ref)
        with nc.Dataset(path, "r+") as ds:
            ds["time"][:] = 0
        old = c.p.sha(path)
        out = c.private_out(self.root / "out")
        dates.repair(path, ref, out, "2090-2100")
        self.assertEqual(c.p.sha(path), old)
        with nc.Dataset(out / path.name) as ds:
            dates.check_time(ds, "2090-2100", "DJF")
        with nc.Dataset(path, "r+") as ds:
            ds.climatology_season = "SON"
        with self.assertRaises(ValueError):
            dates.repair(path, ref, c.private_out(self.root / "bad"), "2090-2100")


# ==============================================================================
# Chlorophyll factors, units and ensemble exclusion
# ==============================================================================


class Chlorophyll(Sandbox):
    def test_bounds(self):
        h = np.array([1, 1, 1, 1, 0, np.nan, 1e-13])
        f = np.array([0.01, 100, 0.009, 101, 1, 1, 1])
        d = np.array([np.log(0.01), np.log(100), np.nan, np.nan, 0, np.nan, 0])
        q = np.array([1, 1, 0, 0, 1, 1, 1])
        self.assertEqual(chl.delta_check(h, f, d, q), (2, 2))
        d[3] = 0
        with self.assertRaises(AssertionError):
            chl.delta_check(h, f, d, q)

    def test_native(self):
        src = fixture(self.root, (c.UK, *self.group))
        for role in ("historical", "future", "base"):
            out = c.variable_path(src[role], "chl")
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src[role], out)
            with nc.Dataset(out, "r+") as ds:
                ds.renameVariable("o2", "chl")
                ds["chl"].units = "mg m-3" if role == "base" else "kg m-3"
                ds["chl"][:] = 2 if role == "future" else 1
        target = self.root / "delta.nc"
        shutil.copyfile(c.variable_path(src["future"], "chl"), target)
        with nc.Dataset(target, "r+") as ds:
            ds["chl"][:] = np.log(2.0)
            ds["chl"].setncatts(
                dict(
                    delta_mode="log_ratio",
                    units="1",
                    invalid_log_ratio_policy="no_change",
                    log_ratio_floor=1e-12,
                    log_ratio_min_factor=0.01,
                    log_ratio_max_factor=100.0,
                )
            )
            ds.createVariable(chl.FLAG, "i1", c.p.DIMS)[:] = 1
        result = chl.native(self.root, self.group, {c.UK + "/native": target})
        self.assertEqual(result["to_mg_m3"], 1e6)

    def test_statistics(self):
        data = fixture(self.root, (c.UK, *self.group))["base"]
        paths = {}
        for key in (
            [m + "/0p05" for m in c.b.MODELS] + [c.UK + "/fine"] + ["0p05/" + k for k in c.b.STATS]
        ):
            target = self.root / (key.replace("/", "-") + ".nc")
            paths[key] = target
            shutil.copyfile(data, target)
            with nc.Dataset(target, "r+") as ds:
                count = key.endswith("model_count")
                field = "model_count" if count else "chl"
                ds.renameVariable("o2", field)
                ds[field].units = "1" if count else "mg m-3"
                ds[field].anomaly_mode = "log_ratio"
                ds[field][:] = 5 if count else 0 if key.endswith("model_sd") else 2
                ds.ensemble_members = " ".join(c.b.MODELS)
                if key.startswith(c.UK):
                    flag = ds.createVariable(chl.FLAG, "i1", c.p.DIMS)
                    flag[:] = 1
                    flag[0, 1, 0, 0] = 0
                    ds[field][0, 1, 0, 0] = np.ma.masked
                elif count:
                    ds[field][0, 1, 0, 0] = 4
        self.assertEqual(
            chl.check_grid(self.root, self.group, paths, "0p05", False)[1]["qc_zero"], 1
        )
        with nc.Dataset(paths["0p05/model_count"], "r+") as ds:
            ds["model_count"][0, 1, 0, 0] = 5
        with self.assertRaises(AssertionError):
            chl.check_grid(self.root, self.group, paths, "0p05", False)

    def test_unavailable(self):
        self.assertFalse(chl.run(self.root, [8], self.root, False))
        self.assertTrue(
            all(
                json.loads(path.read_text())["status"] == "UNKNOWN"
                for path in self.root.glob("*.json")
            )
        )


# ==============================================================================
# Diagnostic slices and private exports
# ==============================================================================


class Diagnostics(Sandbox):
    def test_section(self):
        f = self.root / "example.nc"
        with nc.Dataset(f, "w") as ds:
            for name, values in (
                ("time", [0]),
                ("depth", range(50)),
                ("lat", [-21, -20, -1, 0]),
                ("lon", [-91, -90]),
            ):
                ds.createDimension(name, len(values))
                ds.createVariable(name, "f8", (name,))[:] = values
            ds.createVariable("o2", "f4", c.p.DIMS)[:] = 23
            np.testing.assert_allclose(figures.section(ds), 23)

    @unittest.skipUnless(
        os.environ.get("O2_EXPORT_TESTS") == "yes", "Optional CDO/GDAL/Parquet integration"
    )
    def test_generation(self):
        src = fixture(self.root, (c.UK, *self.group))["base"]
        with nc.Dataset(src, "r+") as ds:
            ds["o2"][0, 0] = 20.0
            ds["o2"][0, 2] = 35.654
            ds["depth"][:] = [0.494, 1.54, 6.44]
        rel = c.b.targets(self.root, self.group)["0p05/model_mean"].relative_to(
            self.root / "ocean_downscaling_products"
        )
        with patch.object(exports, "TOOLS", self.root / "workers"):
            exports.TOOLS.mkdir()
            from assemble import prepare_workers

            prepare_workers(exports.TOOLS)
            for family in exports.FAMILIES:
                dest = c.private_out(self.root / family)
                exports.generate(
                    dest,
                    src,
                    rel,
                    family,
                    exports.formats("0p05/model_mean", family, ""),
                    c.p.sha(src),
                )
                self.assertTrue((dest / "verified.json").is_file())


if __name__ == "__main__":
    unittest.main()
