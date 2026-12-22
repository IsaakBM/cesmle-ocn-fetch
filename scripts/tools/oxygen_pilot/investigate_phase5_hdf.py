"""Offline investigation of GRIT 1366634. Only temporary synthetic files are used."""
from contextlib import redirect_stdout
import hashlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import netCDF4 as nc
import numpy as np

import phase5 as pilot
from test_phase5 import fixture


# This hook models a one-off read error after the first layer has been written.
# It is used only in a disposable subprocess with synthetic files.
FAULT = """
import oxygen_transfer as o
original = o.values
def injected(field, key):
    if field.name == 'o2' and field.shape[-1] == 11 and key == (0, 1):
        raise RuntimeError('NetCDF: HDF error (injected fine read)')
    return original(field, key)
o.values = injected
"""

# Run h5py separately from netCDF4. Their local wheels use different HDF5 builds.
DAMAGE = """
import h5py, sys
with h5py.File(sys.argv[1], 'r') as ds:
    v = ds['o2']
    assert v.compression == 'gzip'
    offset = v.id.get_chunk_info_by_coord((0, 1, 0, 0)).byte_offset
with open(sys.argv[1], 'r+b') as stream:
    stream.seek(offset)
    byte = stream.read(1)
    stream.seek(offset)
    stream.write(bytes([byte[0] ^ 255]))
"""


def fingerprint(path):
    st = path.stat()
    with path.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, checksum


class RestoreInvestigation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="phase5-hdf-offline-")
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        cls.root = root
        package = root/"package"
        with redirect_stdout(io.StringIO()):
            pilot.package(package)
        cls.worker = package/"candidate"
        case = pilot.JULY
        paths = fixture(root/"sources", case)
        shapes = {k: (1, 3, n, n) for k, n in dict(native=3, quarter=3, fine=11, coarse=3).items()}
        cls.shapes = shapes
        logs = root/"logs"
        logs.mkdir()
        with redirect_stdout(io.StringIO()):
            result = pilot.pair(0, case, root, logs, paths, package, shapes)
        if set(result["verified"]) != set(shapes):
            raise AssertionError("Incomplete control pair")
        cls.fine = pilot.one(root/"candidate"/"fine")
        cls.control = pilot.one(root/"reference"/"coarse")
        cls.raw = root/"original-remap.nc"
        # Regenerate an untouched intermediate using the pilot's final CDO operation.
        subprocess.run(["cdo", "-s", "-L", "-O", "-f", "nc4c", "-z", "zip_1",
                        "remapdis,"+str(paths["coarse"]), "-selname,o2,"+pilot.FLAG,
                        cls.fine, cls.raw], check=True)
        script = (cls.worker/pilot.ADD).read_text()
        cls.restore = script.split("<<'PY_RESTORE_CLIMATOLOGY_TIME'\n", 1)[1].split(
            "\nPY_RESTORE_CLIMATOLOGY_TIME", 1)[0]
        cls.expected = fingerprint(cls.fine), fingerprint(cls.raw)

    def restore_copy(self, fine, raw, output, hook=""):
        self.assertFalse(output.exists())
        shutil.copyfile(raw, output)
        self.assertEqual(fingerprint(raw)[-1], fingerprint(output)[-1])
        return subprocess.run([sys.executable, "-B", "-", fine, output], cwd=self.worker,
                              text=True, input=hook+self.restore, capture_output=True)

    def check_inputs(self, fine=None, raw=None, expected=None):
        if (fingerprint(fine or self.fine), fingerprint(raw or self.raw)) != (expected or self.expected):
            raise ValueError("Remap inputs changed")

    def check_result(self, path):
        return pilot.compare(self.control, path, "coarse", pilot.JULY, self.shapes["coarse"])

    def test_fresh_restore_after_one_failed_read(self):
        self.check_inputs()
        broken = self.root/"partial.nc"
        res = self.restore_copy(self.fine, self.raw, broken, FAULT)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("injected fine read", res.stderr)
        self.assertNotEqual(fingerprint(broken)[-1], self.expected[1][-1])
        self.check_inputs()
        fresh = self.root/"clean-replay.nc"
        res = self.restore_copy(self.fine, self.raw, fresh)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.check_inputs()
        self.check_result(fresh)
        pilot.compare(pilot.one(self.root/"reference"/"fine"), self.fine, "fine",
                      pilot.JULY, self.shapes["fine"])

    def test_real_unreadable_chunk(self):
        damaged = self.root/"damaged.nc"
        shutil.copyfile(self.fine, damaged)
        before = fingerprint(damaged)
        subprocess.run([sys.executable, "-B", "-c", DAMAGE, damaged], check=True)
        os.utime(damaged, ns=(damaged.stat().st_atime_ns, before[3]))
        after = fingerprint(damaged)
        self.assertEqual(before[:-1], after[:-1])
        self.assertNotEqual(before[-1], after[-1])
        with self.assertRaisesRegex(ValueError, "Remap inputs changed"):
            self.check_inputs(fine=damaged, expected=(before, self.expected[1]))
        # Even if damage predates a fingerprint, the full fine-layer read must fail.
        for n in range(2):
            res = self.restore_copy(damaged, self.raw, self.root/f"bad-{n}.nc")
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("NetCDF: HDF error", res.stderr)
            self.assertIn('values(source["o2"], key)', res.stderr)
        self.check_inputs()

    def test_wet_centre_must_remain_supported(self):
        invalid = self.root/"lost-centre.nc"
        shutil.copyfile(self.raw, invalid)
        with nc.Dataset(invalid, "r+") as ds:
            for name in ("o2", pilot.FLAG):
                ds[name][0, 1, 1, 1] = np.ma.masked
        res = self.restore_copy(self.fine, invalid, self.root/"missing.nc")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("Lost wet oxygen cells", res.stderr)

    def test_invalid_coarse_data_and_dates(self):
        invalid = self.root/"invalid.nc"
        shutil.copyfile(self.raw, invalid)
        with nc.Dataset(invalid, "r+") as ds:
            ds["o2"][0, 1, 1, 1] = -1
        res = self.restore_copy(self.fine, invalid, self.root/"negative.nc")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("Invalid oxygen", res.stderr)
        bad = self.root/"altered.nc"
        for name, key, value in (("time_bnds", (0, 1), 0), ("o2", (0, 1, 1, 1), 11),
                                 (pilot.FLAG, (0, 1, 1, 1), 2), ("o2", (0, 1, 1, 1), np.ma.masked)):
            with self.subTest(name=name, value=value):
                shutil.copyfile(pilot.one(self.root/"candidate"/"coarse"), bad)
                with nc.Dataset(bad, "r+") as ds:
                    ds[name][key] = value
                with self.assertRaises((AssertionError, ValueError)):
                    self.check_result(bad)


if __name__ == "__main__":
    unittest.main(verbosity=2)
