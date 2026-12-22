"""Small local Phase 5 regression. No SSH or Slurm calls."""
import errno
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import netCDF4 as nc
import numpy as np
import phase5 as p


def fixture(folder, case):
    paths = p.inputs(case, folder)
    for role, path in paths.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        if role in ("fine", "coarse"):
            size, step = (11, .05) if role == "fine" else (3, .25)
            path.write_text(f"gridtype = lonlat\nxsize = {size}\nysize = {size}\n"
                            f"xfirst = 0\nyfirst = 0\nxinc = {step}\nyinc = {step}\n")
            continue
        token = case[3]
        start, end, mid = p.dates(case[2] if role == "future" else p.HIST, token)
        field = "thetao" if role == "mask" else "o2"
        size, step = (11, .05) if role in ("base", "mask") else (3, .25)
        with nc.Dataset(path, "w") as ds:
            for axis, n, units in (("lat", size, "degrees_north"), ("lon", size, "degrees_east"),
                                   ("depth", 3, "m"), ("time", 1, "days since 2000-01-01")):
                ds.createDimension(axis, n)
                x = ds.createVariable(axis, "f8", (axis,))
                x.units = units
                x[:] = np.arange(n)*step if axis in ("lon", "lat") else np.arange(n)
            ds["depth"].positive = "down"
            ds.createDimension("bnds", 2)
            b = ds.createVariable("time_bnds", "f8", ("time", "bnds"))
            t = ds["time"]
            t.climatology = "time_bnds"
            b.units = t.units
            b.calendar = t.calendar = "proleptic_gregorian"
            t[:] = nc.date2num([mid], t.units, t.calendar)
            b[:] = nc.date2num([[start, end]], b.units, b.calendar)
            ds.climatology_window_start = str(start.date())
            ds.climatology_window_end = str(end.date())
            years = 11 if role == "future" else 9
            if token:
                ds.climatology_product_type = p.mode(token)
                if token.isdigit():
                    ds.climatology_month = int(token)
                    ds.climatology_selected_timesteps = years
                    ds.createVariable("climatology_bnds", "f8", ("time", "bnds"))[:] = [[0, 123]]
                else:
                    ds.climatology_season = token
                    ds.climatology_selected_timesteps = 3 * years
                    ds.climatology_season_years = years
                    ds.climatology_weighting = "source-calendar month lengths"
            v = ds.createVariable(field, "f4", p.DIMS, fill_value=-9999.)
            v.units = "degrees_C" if field == "thetao" else ("mmol m-3" if role == "base" else "mol m-3")
            v[:] = dict(historical=.1, future=.05, mask=1., base=20.)[role]
            if size == 3:
                v[0, 0] = np.ma.masked
                v[0, 2] = np.ma.masked
            elif role == "base":
                v[0, 0] = np.ma.masked
    return paths


class Pilot(unittest.TestCase):
    @mock.patch("time.sleep")
    def test_retry(self, sleep):
        path = p.inputs(p.JULY)["base"]
        info = Path(__file__).stat()
        errors = [OSError(n, "transient") for n in (errno.ENOENT, errno.ESTALE, errno.EIO, errno.ETIMEDOUT)]
        with mock.patch.object(Path, "stat", side_effect=errors+[info]) as lookup:
            self.assertEqual(p.source_signatures([path]),
                             [(info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)])
            self.assertEqual(lookup.call_count, 5)
            self.assertEqual(sleep.call_args_list, [mock.call(s) for s in (1, 2, 4, 8)])
        sleep.reset_mock()
        with mock.patch.object(Path, "stat", side_effect=errors[0]) as lookup:
            with self.assertRaises(FileNotFoundError):
                p.identity(path)
            self.assertEqual(lookup.call_count, 5)
            self.assertEqual(sleep.call_count, 4)

    @mock.patch("time.sleep")
    def test_no_retry(self, sleep):
        for path, code in ((p.SB5/"file", errno.EACCES), (Path("/dev/shm/local"), errno.ENOENT),
                           (Path("/home/SB50/file"), errno.EIO)):
            with mock.patch.object(Path, "stat", side_effect=OSError(code, "fatal")) as lookup:
                with self.assertRaises(OSError):
                    p.source_stat(path)
                lookup.assert_called_once()
        sleep.assert_not_called()

    @mock.patch("time.sleep")
    def test_changed_after_retry(self, sleep):
        path = p.inputs(p.JULY)["base"]
        info = Path(__file__).stat()
        changed = mock.Mock(st_ino=info.st_ino+1, st_size=info.st_size, st_mtime_ns=info.st_mtime_ns,
                            st_dev=info.st_dev)
        with mock.patch.object(Path, "stat", side_effect=[info, OSError(errno.ENOENT, "lost"), changed]), \
                mock.patch.object(p, "run_variant") as run:
            with self.assertRaisesRegex(ValueError, "Input changed"):
                p.pair(0, p.JULY, Path("."), Path("."), {"base": path}, Path("."), {})
            run.assert_called_once()
        sleep.assert_called_once_with(1)

    def test_exclusions(self):
        launcher = (p.HERE/p.LAUNCHER).read_text().splitlines()
        self.assertIn("#SBATCH --exclude=hpc-11.grit.ucsb.edu,hpc-17.grit.ucsb.edu", launcher)
        for node in ("hpc-11.grit.ucsb.edu", "hpc-17.grit.ucsb.edu"):
            with mock.patch.object(p, "NODE", node), self.assertRaisesRegex(ValueError, "allocation"):
                p.check_queue(f"8|o2-phase5|RUNNING|{node}", "8")

    def test_scratch_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp).resolve()
            root = parent/"pilot"
            root.mkdir()
            with mock.patch.object(p, "SCRATCH", parent), mock.patch.object(p, "command") as command, \
                    mock.patch.object(p.shutil, "disk_usage") as usage:
                command.side_effect = ["pilot", "beegfs", "pilot", "tmpfs", "pilot", "beegfs"]
                usage.return_value.free = 224*p.GIB
                self.assertEqual(p.scratch_root(), root)
                with self.assertRaisesRegex(ValueError, "BeeGFS"):
                    p.scratch_root()
                usage.return_value.free -= 1
                with self.assertRaisesRegex(ValueError, "Insufficient"):
                    p.scratch_root()
                command.side_effect = ["other"]
                (parent/"other").symlink_to(root)
                with self.assertRaisesRegex(ValueError, "Unsafe"):
                    p.scratch_root()

    def test_scratch_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(RuntimeError, "worker failed"):
                with p.case_workspace(root, "8") as private:
                    self.assertEqual(private.parent, root)
                    self.assertEqual(private.stat().st_mode & 0o777, 0o700)
                    raise RuntimeError("worker failed")
            self.assertFalse(private.exists())
            with self.assertRaisesRegex(ValueError, "directory changed"):
                with p.case_workspace(root, "9") as private:
                    private.rename(root/"held")
                    private.mkdir()
                    (private/"keep").touch()
            self.assertTrue((private/"keep").exists())
            with self.assertRaises(FileNotFoundError):
                with p.case_workspace(root, "10") as private:
                    private.rename(root/"lost")

    def test_queue(self):
        row = "8|o2-phase5|RUNNING|" + p.NODE
        p.check_queue(row, "8")
        for text in ("", row.replace("RUNNING", "PENDING"), row + "\n9|seasonal|RUNNING|other"):
            with self.assertRaises(ValueError):
                p.check_queue(text, "8")

    def test_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scripts = root/"scripts"
            p.package(scripts)
            for variant in p.REVISIONS:
                batch = (scripts/variant/p.DELTA).read_text()
                self.assertIn("def source_stat(path):", batch)
                self.assertIn("if signatures != " + ("source_signatures" if variant == "reference" else "signatures_of") + "(paths):", batch)
                self.assertNotIn("p.stat() for p in paths", batch)
            for i in range(len(p.CASES)):
                case = p.CASES[i]
                work = root/str(i)
                logs = work/"logs"
                logs.mkdir(parents=True)
                paths = fixture(work/"sources", case)
                before = {q: p.sha(q) for q in paths.values()}
                shapes = {k: (1, 3, n, n) for k, n in dict(native=3, quarter=3, fine=11, coarse=3).items()}
                with p.case_workspace(work, "42") as private:
                    row = p.pair(i, case, private, logs, paths, scripts, shapes)
                    self.assertEqual(row["order"][0], "candidate" if i % 2 else "reference")
                    self.assertEqual(set(row["verified"]), set(shapes))
                    self.assertEqual(before, {q: p.sha(q) for q in paths.values()})
                    json.dumps(row)
                    left, right = [p.one(private/v/"fine") for v in p.REVISIONS]
                    with nc.Dataset(right, "r+") as ds:
                        ds["time_bnds"][0, 1] -= 1
                    with self.assertRaises(AssertionError):
                        p.compare(left, right, "fine", case, shapes["fine"])
                    with nc.Dataset(right, "r+") as ds:
                        ds["time_bnds"][0, 1] += 1
                        np.testing.assert_allclose(ds["o2"][0, 1], 10., atol=1e-5)
                        ds["o2"][0, 1, 1, 1] = 11.
                    with self.assertRaisesRegex(ValueError, "o2 differs"):
                        p.compare(left, right, "fine", case, shapes["fine"])
                self.assertFalse(private.exists())


if __name__ == "__main__":
    unittest.main()
