"""Regional pilot only. Track model-change support separately from its value."""
import csv
import shutil
import subprocess
import sys

import netCDF4 as nc
import numpy as np

from run_subset import CORE, FLAG, MODELS, SCENARIO, WINDOW

sys.path.insert(0, str(CORE))
from oxygen_transfer import restore_output, values

SOURCE = "o2_change_source"
RESOLUTIONS = (("0p05", 20), ("0p25", 4))


def member_file(root, model, res):
    folder = root/"products/future"/model/"member"/SCENARIO/"o2"/WINDOW/res
    path, = folder.glob("*.nc")
    return path


def record_sources(root, model, counts, rows):
    """Audit native donor levels before masking. Preserve the trace for later review."""
    filled, = (root/model/"filled").glob("*.nc")
    trace = root/"products/support"
    trace.mkdir(parents=True, exist_ok=True)
    with (nc.Dataset(filled) as ds, nc.Dataset(member_file(root, model, "0p05")) as member,
          nc.Dataset(trace/f"{model}.nc", "w") as out):
        depth = np.asarray(ds["depth"][:])
        with (nc.Dataset(root/model/"historical.nc") as hist,
              nc.Dataset(root/model/"future.nc") as future):
            # Source models carry two degrees of padding at 1 degree spacing.
            native = np.s_[0, :, 2:-2, 2:-2]
            historical = values(hist["o2"], native)
            projected = values(future["o2"], native)
            paired = np.isfinite(historical) & np.isfinite(projected)
        for dim in ("depth", "lat", "lon"):
            out.createDimension(dim, len(ds[dim]))
            coord = out.createVariable(dim, ds[dim].dtype, (dim,))
            coord.units = ds[dim].units
            coord[:] = ds[dim][:]
        variable = out.createVariable(SOURCE, "i2", ("depth", "lat", "lon"),
                                      fill_value=-999, zlib=True, complevel=1)
        variable.comment = ds[SOURCE].comment
        origin = ds[SOURCE][0].filled(-999)
        assert (origin == -1).sum() == counts["ANOMALY FALLBACK ZERO"]
        # The surface of the output itself can be filled from a deeper donor.
        # Copy its provenance as well, without converting a missing change into a 0.
        base_path = root/"o2.nc"
        with nc.Dataset(base_path) as base:
            wet = np.isfinite(values(base["o2"], 0))
        first = wet.argmax(axis=0)
        core = np.s_[20:-20, 20:-20]
        for k, z in enumerate(depth):
            valid = np.isfinite(values(member["o2"], (0, k)))
            output_fill = valid & ~wet[k]
            if output_fill.any():
                assert (first[output_fill] > k).all()
                y, x = np.where(output_fill)
                source = origin[first[y, x], y, x]
                origin[k, y, x] = np.where((source == -3) | (source == -4), first[y, x], source)
            variable[k] = np.ma.array(origin[k], mask=~valid)
            code = origin[k][core]
            keep = valid[core]
            raw = values(ds["o2"], (0, k))[core]
            if not output_fill.any():
                np.testing.assert_array_equal(keep & (code == -3), keep & np.isfinite(raw))
            # Validate every explicitly borrowed D and H against the paired donor.
            vertical = (code >= 0) & keep
            for j in np.unique(code[vertical]):
                assert j > k
                choose = (code == j) & keep
                for field in ("o2_filled", "o2_model_historical_filled"):
                    a = values(ds[field], (0, k))[core][choose]
                    b = values(ds[field], (0, int(j)))[core][choose]
                    assert np.isfinite(a).all()
                    np.testing.assert_array_equal(a, b)
            donors = depth[code[vertical]]
            rows.append(dict(model=model, depth_m=float(z), wet=int(keep.sum()),
                             native_historical=int(np.isfinite(historical[k]).sum()),
                             native_future=int(np.isfinite(projected[k]).sum()),
                             native_paired=int(paired[k].sum()),
                             direct=int(((code == -3) & keep).sum()),
                             coastal=int(((code == -4) & keep).sum()),
                             propagated=int(((code == -2) & keep).sum()),
                             unsupported=int(((code == -1) & keep).sum()),
                             vertical=int(vertical.sum()), output_top=int(output_fill[core].sum()),
                             donor_min=float(donors.min()) if donors.size else "",
                             donor_median=float(np.median(donors)) if donors.size else "",
                             donor_max=float(donors.max()) if donors.size else "",
                             donor_gt10m=int((donors > 10).sum()),
                             donor_gt30m=int((donors > 30).sum())))
            assert sum(rows[-1][key] for key in ("direct", "coastal", "propagated", "unsupported",
                                               "vertical")) == keep.sum()
    return origin == -1


def filter_member(root, model, coarse, counts, rows):
    """Keep control data on scratch. Regrid supported values only, enforcing centre coverage."""
    unsupported = record_sources(root, model, counts, rows)
    native = member_file(root, model, "0p05")
    quarter = member_file(root, model, "0p25")
    for res, path in (("0p05", native), ("0p25", quarter)):
        shutil.copyfile(path, root/model/f"control-{res}.nc")
    with nc.Dataset(native, "r+") as ds:
        for k in range(len(unsupported)):
            if unsupported[k].any():
                for name in ("o2", FLAG):
                    a = values(ds[name], (0, k))
                    ds[name][0, k] = np.ma.array(a, mask=np.isnan(a) | unsupported[k])
        ds["o2"].ensemble_support = "Exclude missing-donor fallback, retain actual zero changes"
    masked = root/model/"remap_supported.nc"
    subprocess.run(["cdo", "-s", f"remapdis,{coarse}", f"-selname,o2,{FLAG}", native, masked],
                   check=True)
    with nc.Dataset(native) as fine, nc.Dataset(masked, "r+") as remap, nc.Dataset(quarter, "r+") as dest:
        restore_output(fine, remap)
        for k in range(len(unsupported)):
            for name in ("o2", FLAG):
                a = values(remap[name], (0, k))
                dest[name][0, k] = np.ma.masked_invalid(a)
            np.testing.assert_array_equal(np.isfinite(values(dest["o2"], (0, k))),
                                          np.isfinite(values(fine["o2"], (0, k)))[::5, ::5])
        dest["o2"].ensemble_support = "Remap supported donors only and require a supported centre"


def write_csv(path, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def stats(a):
    """Reference calculation with no mean at n=0 and no sample SD below n=2."""
    n = np.isfinite(a).sum(axis=0)
    mean = np.divide(np.nansum(a, axis=0), n, out=np.full(n.shape, np.nan), where=n > 0)
    ss = np.nansum((a-mean)**2, axis=0)
    sd = np.sqrt(np.divide(ss, n-1, out=np.full(n.shape, np.nan), where=n > 1))
    return n, mean, sd


def compare(root, res, pad):
    """Measure differences on the same unpadded wet grid. Never count land as n=0."""
    from contextlib import ExitStack
    rows = []
    with ExitStack() as ctx:
        def read(path):
            return ctx.enter_context(nc.Dataset(path))
        old = [read(root/model/f"control-{res}.nc") for model in MODELS]
        new = [read(member_file(root, model, res)) for model in MODELS]
        results = []
        for name in ("count", "mean", "sd"):
            folder = root/"products/future/ensemble"/("model_"+name)/SCENARIO/"o2"/WINDOW/res
            path, = folder.glob("*.nc")
            results.append(read(path)["model_count" if name == "count" else "o2"])
        for k, z in enumerate(old[0]["depth"][:]):
            key = np.s_[0, k, pad:-pad, pad:-pad]
            a, b = (np.stack([values(ds["o2"], key) for ds in group]) for group in (old, new))
            n0, m0, s0 = stats(a)
            n, m, s = stats(b)
            for field, ref in zip(results, (n, m, s)):
                np.testing.assert_allclose(values(field, key), ref, atol=2e-5)
            assert (n <= n0).all()
            if res == "0p05":
                np.testing.assert_array_equal(a[np.isfinite(b)], b[np.isfinite(b)])
            wet = n0 > 0
            changed = n < n0
            row = dict(resolution=res, depth_m=float(z), wet=int(wet.sum()),
                       excluded=int((n0-n).sum()), reduced=int(changed.sum()))
            row.update({f"n{i}": int(((n == i) & wet).sum()) for i in range(6)})
            for stat, diff in (("mean", m-m0), ("sd", s-s0)):
                finite = diff[changed & np.isfinite(diff)]
                row[stat+"_delta_avg"] = float(finite.mean()) if finite.size else ""
                row[stat+"_abs_max"] = float(np.abs(finite).max()) if finite.size else ""
            rows.append(row)
    write_csv(root/f"comparison-{res}.csv", rows)
