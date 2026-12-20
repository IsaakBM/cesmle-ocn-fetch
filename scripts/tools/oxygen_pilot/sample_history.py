"""Stream a small monthly subset of completed historical NetCDFs to stdout."""
from pathlib import Path
import sys
import time

from netCDF4 import Dataset, num2date
import numpy as np

ROOT = Path("/home/SB5")
MEMBERS = {
    "CNRM-ESM2-1": "r1i1p1f2", "IPSL-CM6A-LR": "r1i1p1f1",
    "MPI-ESM1-2-HR": "r1i1p1f1", "MPI-ESM1-2-LR": "r1i1p1f1",
    "UKESM1-0-LL": "r1i1p1f2",
}
LATS = np.array([-55, -50, -45, -40, -35, -30, -25, -20, -15, -10, -5, -1, 0, 5, 10])
LONS = np.arange(-94, -69)
LEVELS = [0, 18, 22, 26, 28, 29, 30, 31]
MONTHS = [200512] + [100*y+m for y in range(2006, 2015) for m in range(1, 13)]


def extract(folder, step, depths):
    values = np.full((len(MONTHS), len(LEVELS), len(LATS), len(LONS)), np.nan, dtype="f4")
    days = np.zeros(len(MONTHS), dtype=int)
    source = []
    y, x = (LATS+90)*step, (LONS+180)*step
    for path in sorted(folder.glob("*.nc")):
        with Dataset(path) as ds:
            t = ds["time"]
            dates = num2date(t[:], t.units, calendar=t.calendar)
            a = ds["o2"]
            if a.dimensions != ("time", "depth", "lat", "lon") or ds["depth"].units != "m":
                raise ValueError(path)
            if a.units != ("mol m-3" if step == 1 else "mmol m-3"):
                raise ValueError(path)
            np.testing.assert_allclose(ds["lat"][y], LATS)
            np.testing.assert_allclose(ds["lon"][x], LONS)
            z = np.asarray(ds["depth"][LEVELS])
            if depths is None:
                depths = z
            np.testing.assert_allclose(z, depths, atol=0.001)
            for i, date in enumerate(dates):
                month = date.year*100 + date.month
                if month not in MONTHS:
                    continue
                j = MONTHS.index(month)
                if days[j]:
                    raise ValueError(f"Duplicate {month} in {path}")
                days[j] = date.daysinmonth
                source.append(f"{month} {path} {a.units} {t.calendar}")
                # One time and depth at a time. Hindcast chunks span a row,
                # model chunks span a plane. Read only the needed chunks.
                for k, level in enumerate(LEVELS):
                    if step == 1:
                        block = a[i, level, y[0]:y[-1]+1, x[0]:x[-1]+1][y-y[0], :]
                    else:
                        block = a[i, level, y, x[0]:x[-1]+1:step]
                    values[j, k] = np.ma.filled(block, np.nan)
                time.sleep(0.04)
    if not days.all():
        raise ValueError(f"Missing months in {folder}: {np.array(MONTHS)[days==0]}")
    return values, days, source, depths


def main():
    folders = [ROOT/"reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p25/o2/on_glorys"]
    folders += [ROOT/"ipcc_esgf/monthly_1deg"/model/member/"historical/o2/on_glorys"
                for model, member in MEMBERS.items()]
    depths = None
    values, days, sources = [], [], []
    for i, folder in enumerate(folders):
        block, weights, source, depths = extract(folder, 1 if i else 4, depths)
        values.append(block)
        days.append(weights)
        sources.append(source)
        print(f"Read {folder} ({len(source)} months)", file=sys.stderr, flush=True)
    np.savez_compressed(sys.stdout.buffer, oxygen=values, days=days, sources=sources,
                        units=["mmol m-3"]+["mol m-3"]*5, names=["hindcast", *MEMBERS],
                        lat=LATS, lon=LONS, depth=depths, months=MONTHS)


if __name__ == "__main__":
    main()
