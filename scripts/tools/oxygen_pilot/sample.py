"""Read aligned, completed oxygen fields on GRIT. Stream samples to stdout."""
import csv
from pathlib import Path
import sys

import numpy as np
from netCDF4 import Dataset

ROOT = Path("/home/SB5")
HIND = ROOT / "reanalysis/global_ocean_biogeochemistry_hindcast/monthly_0p05_glorys_coast/o2"
MODELS = {
    "CNRM-ESM2-1": "r1i1p1f2", "IPSL-CM6A-LR": "r1i1p1f1",
    "MPI-ESM1-2-HR": "r1i1p1f1", "MPI-ESM1-2-LR": "r1i1p1f1",
    "UKESM1-0-LL": "r1i1p1f2",
}
SLICES = [("windows", ""), ("monthly", "month_01_")] + [
    ("seasonal", f"season_{s}_") for s in ("DJF", "MAM", "JJA", "SON")
]
LATS = np.array([-55, -45, -35, -25, -15, -10, -5, -1])
LONS = np.arange(-94, -78)
DEPTHS = [318.127, 380.213, 453.938, 541.089]


def read(folder, pattern, step):
    path, = folder.glob(pattern)
    with Dataset(path, "r") as ds:
        v = ds["o2"]
        if v.dimensions != ("time", "depth", "lat", "lon") or v.shape[0] != 1:
            raise ValueError(f"Unexpected dimensions for {path}")
        iy, ix = (90 + LATS) * step, (180 + LONS) * step
        np.testing.assert_allclose(ds["lat"][iy], LATS)
        np.testing.assert_allclose(ds["lon"][ix], LONS)
        np.testing.assert_allclose(ds["depth"][28:32], DEPTHS, atol=.001)
        # Read one small strided rectangle, retaining missing values as NaNs.
        block = v[0, 28:32, iy[0]:iy[-1]+1:step, ix[0]:ix[-1]+1:step]
        values = np.ma.filled(block.astype(float), np.nan)[:, LATS-LATS[0], :]
        return values, v.units


def main():
    out = csv.writer(sys.stdout, lineterminator="\n")
    out.writerow(["model", "slice", "depth_m", "lat", "lon", "baseline", "historical",
                  "future", "delta", "baseline_unit", "historical_unit", "future_unit", "delta_unit"])
    for kind, tag in SLICES:
        b, bu = read(HIND / f"clim_{kind}", f"*_clim_{tag}2006-2014_grid_0p05_global.nc", 20)
        for model, member in MODELS.items():
            root = ROOT / "ipcc_esgf/monthly_1deg" / model / member
            scenario = root / "ssp585/o2"
            h, hu = read(root / "historical/o2" / f"clim_{kind}", f"*_clim_{tag}2006-2014.nc", 1)
            f, fu = read(scenario / f"clim_{kind}", f"*_clim_{tag}2090-2100.nc", 1)
            d, du = read(scenario / f"delta_{kind}_0p25",
                         f"*_{tag}delta_2090-2100_minus_2006-2014_grid_0p25_global.nc", 4)
            for idx in np.ndindex(b.shape):
                k, i, j = idx
                out.writerow([model, tag.strip("_") or "annual", DEPTHS[k], LATS[i], LONS[j],
                              b[idx], h[idx], f[idx], d[idx], bu, hu, fu, du])
            sys.stdout.flush()


if __name__ == "__main__":
    main()
