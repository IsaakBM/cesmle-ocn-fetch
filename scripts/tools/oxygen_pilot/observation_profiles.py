"""Extract profile-level measurements at pilot depths. All downloads are local inputs."""
import csv
from collections import defaultdict
from datetime import datetime
from pathlib import Path
import sys

import gsw
import netCDF4 as nc
import numpy as np

from compare import write


def inventory():
    import gzip
    root = Path(sys.argv[1])
    names = set()
    with gzip.open(root / "argo.gz", "rt") as stream:
        for row in csv.DictReader(line for line in stream if not line.startswith("#")):
            pars = row["parameters"].split()
            if ("2011" <= row["date"] < "2015" and "DOXY" in pars and
                    -55 <= float(row["latitude"] or 99) <= 10 and
                    -94 <= float(row["longitude"] or 99) <= -70 and
                    row["parameter_data_mode"][pars.index("DOXY")] == "D"):
                names.add(row["file"].split("/profiles/")[0])
    for name in sorted(names):
        print(name)


def argo(root):
    for line in (root/"floats.txt").read_text().splitlines():
        wmo = line.split("/")[1]
        with nc.Dataset(root/"floats"/f"{wmo}.nc") as ds:
            if ds["DOXY_ADJUSTED"].units != "micromole/kg" or ds["PRES_ADJUSTED"].units != "decibar":
                raise ValueError(wmo)
            dates = nc.num2date(ds["JULD"][:], ds["JULD"].units)
            names = nc.chartostring(ds["STATION_PARAMETERS"][:])
            mode = ds["PARAMETER_DATA_MODE"][:].filled(b" ")
            valid = (ds["JULD_QC"][:].filled(b" ") == b"1") & (ds["POSITION_QC"][:].filled(b" ") == b"1")
            lat, lon = [ds[key][:].filled(np.nan) for key in ("LATITUDE", "LONGITUDE")]
            valid &= (lat >= -55) & (lat <= 10) & (lon >= -94) & (lon <= -70)
            fields = ["PRES", "TEMP", "PSAL", "DOXY"]
            arrays = [ds[k+"_ADJUSTED"][:].filled(np.nan) for k in fields]
            qc = [ds[k+"_ADJUSTED_QC"][:].filled(b" ") for k in fields]
            err = ds["DOXY_ADJUSTED_ERROR"][:].filled(np.nan)
            for i in np.flatnonzero(valid):
                if not 2011 <= dates[i].year <= 2014:
                    continue
                if not any(n.strip() == "DOXY" and m == b"D" for n, m in zip(names[i], mode[i])):
                    continue
                ok = np.logical_and.reduce([q[i] == b"1" for q in qc[:3]])
                for flag in (1, 2):
                    use = ok & (qc[3][i] == str(flag).encode())
                    if not use.any():
                        continue
                    p, t, s, o = [a[i, use].astype(float) for a in arrays]
                    z = -gsw.z_from_p(p, lat[i])
                    yield (f"Argo{flag}", wmo, f"{wmo}_{i}", dates[i].strftime("%Y-%m-%d"),
                           lat[i], lon[i], np.array([z, p, t, s, o, err[i, use]]).T)


def ships(root):
    groups = defaultdict(list)
    for name in ("M90", "M91"):
        with (root/(name.lower()+".tab")).open() as stream:
            header = next(line for line in stream if line.startswith("Event\t")).split("\t")
            ix = (4, 5, 6, 7, 8) if name == "M90" else (5, 6, 7, 8, 11)
            if "µmol/kg" not in header[ix[-1]] or (name == "M91" and "Winkler" not in header[11]):
                raise ValueError(header)
            for r in csv.reader(stream, delimiter="\t"):
                if not r or r[0] in ("M90_1552-1", "M90_1553-1"):
                    continue
                try:
                    vals = [float(r[k]) for k in ix]
                except ValueError:  # blank or qualified value
                    continue
                key = (name, name, r[0], r[1][:10], float(r[2]), float(r[3]))
                groups[key].append([*vals, np.nan])
    with (root/"odf.csv").open() as stream:
        rows = csv.DictReader(stream)
        if next(rows)["OXYGEN"] != "UMOL/KG":
            raise ValueError("GP16 oxygen unit")
        for r in rows:
            if any(r[k] != "2" for k in ("OXYGEN_FLAG_W", "CTDSAL_FLAG_W", "BTLNBR_FLAG_W")):
                continue
            key = ("GP16", "GP16", r["STNNBR"]+"_"+r["CASTNO"],
                   datetime.strptime(r["DATE"], "%Y%m%d").date().isoformat(),
                   float(r["latitude"]), float(r["longitude"]))
            groups[key].append([float(r[k]) for k in ("CTDDEPTH", "CTDPRS", "CTDTMP", "CTDSAL", "OXYGEN")]
                               + [np.nan])
    for key, rows in groups.items():
        yield (*key, np.asarray(rows))


def extract(root):
    with np.load(root.parent/"oxygen_history"/"validation.npz") as data:
        depths, lat, lon = (data[k] for k in ("depth", "lat", "lon"))
    for reader in (argo, ships):
        for source, platform, cast, date, y, x, a in reader(root):
            iy, ix = np.argmin(abs(lat-y)), np.argmin(abs(lon-x))
            if source == "GP16":
                if not (lat.min() <= y <= lat.max() and lon.min() <= x <= lon.max()):
                    continue
            elif abs(lat[iy]-y) > .5 or abs(lon[ix]-x) > .5:
                continue
            z, p, t, s, o, err = a.T
            eligible = ((z >= 0) & (p >= 0) & (s > 20) & (s < 42) & (t > -3) & (t < 40)
                        & (o >= 0) & (o < 600) & np.isfinite(a[:, :5]).all(axis=1))
            for k, level in enumerate(depths):
                near = np.flatnonzero(eligible & (abs(z-level) <= (10 if k else 3)))
                if not len(near):
                    continue
                j = near[np.argmin(abs(z[near]-level))]
                sa = gsw.SA_from_SP(s[j], p[j], x, y)
                rho = gsw.rho_t_exact(sa, t[j], p[j])
                if not 990 < rho < 1050:
                    raise ValueError(f"Check density for {cast}")
                yield dict(source=source, platform=platform, cast=cast, date=date, lat=y, lon=x,
                           iy=int(iy), ix=int(ix), k=k, z=z[j], level=level, umol_kg=o[j], density=rho,
                           observed=o[j]*rho/1000, error=err[j]*rho/1000)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[2] == "--inventory":
        inventory()
    else:
        root = Path(sys.argv[1])
        write(root/"profiles.csv", list(extract(root)))
