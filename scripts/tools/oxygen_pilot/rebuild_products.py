#!/usr/bin/env python3
# ==============================================================================
#  Prepare and validate paired oxygen changes and ensemble products
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Resolve the 38 output paths for one scenario, window and period
#    - Preserve model history, change, support flags and source paths
#    - Build the two ensembles and their separate hindcast wet masks
#    - Recompute contributor counts, means and sample SDs by depth
#
#  Inputs
#    Model climatologies, hindcast oxygen and the GLORYS coastal mask.
#
#  Called by rebuild.py in a private workspace before publication.
# ==============================================================================

"""Fixed oxygen release layout and independent per-layer validation."""

from contextlib import ExitStack
from pathlib import Path
import shutil

import netCDF4 as nc
import numpy as np

import phase5 as p
import phase5_checkpoint as cp
from phase5_checkpoint import require


# ==============================================================================
# Configuration and Slurm array order
# ==============================================================================
MODELS = ("CNRM-ESM2-1", "IPSL-CM6A-LR", "MPI-ESM1-2-HR", "MPI-ESM1-2-LR", "UKESM1-0-LL")
SCENARIOS = ("ssp126", "ssp245", "ssp585")
WINDOWS = ("2030-2040", "2050-2060", "2090-2100")
# The empty token selects the whole window. Keep indices stable across restarts.
PERIODS = ("", "DJF", "MAM", "JJA", "SON", *(f"{i:02d}" for i in range(1, 13)))
GROUPS = [(s, w, t) for t in PERIODS for s in SCENARIOS for w in WINDOWS]
GRIDS = {"0p05": ("fine", 1), "0p25": ("coarse", 5)}
# check_stats receives these fields in the order given below.
STATS = ("model_count", "model_mean", "model_sd")
BUILDER = "build_ocean_downscaling_ensemble_products.sh"
SHAPES = {
    k: (1, 50, 180 * r + 1, 360 * r)
    for k, r in dict(native=1, quarter=4, fine=20, coarse=4).items()
}


# ==============================================================================
# Production file names and directory layout
# ==============================================================================
def targets(root, group):
    """Map each model, grid and statistic to its canonical oxygen destination."""
    require(group in GROUPS, "Unsupported group")
    scenario, window, token = group
    folder = p.mode(token) if token else ""
    stage = "delta_" + (folder or "windows")
    tag = p.tag(token)
    future = root / "ocean_downscaling_products/future"
    result = {}
    for model in MODELS:
        realization = p.inputs((model, *group), root)["future"].parents[3].name
        label = f"ipcc_esgf_{model}_{scenario}_{realization}"
        rel = Path(model) / realization / scenario / "o2"
        delta = f"{label}_o2_{tag}delta_{window}_minus_{p.HIST}"
        src = root / "ipcc_esgf/monthly_1deg" / rel
        result[model + "/native"] = src / stage / (delta + ".nc")
        result[model + "/quarter"] = src / (stage + "_0p25") / (delta + "_grid_0p25_global.nc")
        for res, (key, _) in GRIDS.items():
            name = f"{label}_to_hindcast_o2_{tag}downscaled_{window}_grid_{res}_global.nc"
            result[model + "/" + key] = root / "downscaled" / rel / res / window / folder / name
            result[model + "/" + res] = future / rel / window / res / folder / name
    for res in GRIDS:
        for stat in STATS:
            name = f"ocean_downscaling_ensemble_{stat}_o2_{scenario}_{tag}{window}_{res}.nc"
            result[res + "/" + stat] = (
                future / "ensemble" / stat / scenario / "o2" / window / res / folder / name
            )
        # Keep support masks outside the builder's member discovery tree.
        name = f"o2_wet_{scenario}_{tag}{window}_{res}.nc"
        result[res + "/wet"] = (
            root / "ocean_downscaling_support" / scenario / "o2" / window / res / folder / name
        )
    require(len(set(result.values())) == 38, "Unexpected publication set")
    return result


# ==============================================================================
# Paired historical oxygen, native change and grid checks
# ==============================================================================
def array(v, key):
    """Decode one slice with missing values represented as NaN."""
    a = np.ma.asarray(v[key], dtype="f8").filled(np.nan)
    require(not np.isinf(a).any(), f"Nonfinite {v.name}")
    return a


def check_delta(inputs, native):
    """Check that each native change and its history use the same valid pair."""
    with (
        nc.Dataset(inputs["historical"]) as hist,
        nc.Dataset(inputs["future"]) as future,
        nc.Dataset(native) as ds,
    ):
        for axis in p.DIMS[1:]:
            np.testing.assert_array_equal(ds[axis][:], hist[axis][:])
            np.testing.assert_array_equal(ds[axis][:], future[axis][:])
        for k in range(len(ds["depth"])):
            ix = (0, k)
            h, f = array(hist["o2"], ix), array(future["o2"], ix)
            np.testing.assert_allclose(array(ds["o2"], ix), f - h, rtol=1e-6, atol=1e-8)
            np.testing.assert_array_equal(
                array(ds[p.HISTORY], ix), np.where(np.isfinite(f), h, np.nan)
            )


def axes(ds, base, stride):
    """Compare depths and coincident grid centres to the hindcast coordinates."""
    for name in p.DIMS[1:]:
        coord = base[name][:] if name == "depth" else base[name][::stride]
        np.testing.assert_allclose(ds[name][:], coord, atol=1e-6, rtol=0)


# ==============================================================================
# Member copies and permanent source paths
# ==============================================================================
def projections(model, inputs, root, paths, context, group, shapes, guard, stage_factory=cp.Stages):
    """Keep the pilot checkpoints immutable. Restore permanent provenance in private copies."""
    quarter = p.one(root / "quarter")
    target = paths[model + "/quarter"]
    _, window, token = group

    def validate(path, stage):
        cp.validate_layers(
            path, stage, p.DIMS, shapes[stage], lambda ds: p.verify_time(ds, window, token, True)
        )
        original = p.one(root / stage)
        with nc.Dataset(path) as ds, nc.Dataset(original) as src:
            require(
                ds.downscaling_anomaly_file == str(target)
                and ds.downscaling_baseline_file == str(inputs["base"])
                and ds.downscaling_coastal_mask_file == str(inputs["mask"]),
                "Invalid source paths",
            )
            for k in range(shapes[stage][1]):
                for name in ("o2", p.FLAG):
                    np.testing.assert_array_equal(array(ds[name], (0, k)), array(src[name], (0, k)))

    def produce(work):
        for key in ("fine", "coarse"):
            src = p.one(root / key)
            dest = cp.private_dir(work / key) / paths[model + "/" + key].name
            shutil.copyfile(src, dest)
            with nc.Dataset(dest, "r+") as ds:
                # The whole-window worker omits these attributes. Check all supplied
                # paths against the verified inputs before recording permanent paths.
                for attr, source in (
                    ("downscaling_anomaly_file", quarter),
                    ("downscaling_baseline_file", inputs["base"]),
                    ("downscaling_coastal_mask_file", inputs["mask"]),
                ):
                    if token or attr in ds.ncattrs():
                        require(
                            ds.getncattr(attr) == str(source), "Wrong checkpoint source: " + attr
                        )
                    else:
                        ds.setncattr(attr, str(source))
                ds.downscaling_anomaly_file = str(target)
        return {}

    stage = stage_factory(cp.private_dir(root / "release"), context, validate, guard)
    stage.step("provenance", ("fine", "coarse"), produce)
    return stage.files


# ==============================================================================
# Ensemble construction and wet masks
# ==============================================================================
def ensemble(work, builder, group, res, members, paths, base, log):
    """Build one resolution from exactly five privately staged member files."""
    scenario, window, token = group
    product = work / "products"
    final = paths[MODELS[0] + "/" + res].parents[6 + bool(token)]
    require(final.name == "future", "Wrong ensemble root")
    for model, src in members.items():
        link = product / "future" / paths[model + "/" + res].relative_to(final)
        link.parent.mkdir(parents=True)
        link.symlink_to(src)
    env = dict(
        VAR="o2",
        PRODUCT_ROOT=product,
        SCENARIO=scenario,
        WINDOW=window,
        RESOLUTION=res,
        MODELS=" ".join(MODELS),
        MIN_MODELS=5,
        VALIDATE_INPUT_TIME="fail",
        CLIMATOLOGY_MODE=p.mode(token),
        OXYGEN_REBUILD_PERIOD=token,
    )
    result = p.worker(builder, env, work, log)
    for stat in STATS:
        dest = paths[res + "/" + stat]
        out = cp.private_dir(work / stat) / dest.name
        (product / "future" / dest.relative_to(final)).rename(out)
        # ncatted is optional on the cluster. Always record all five contributors' paths.
        with nc.Dataset(out, "r+") as ds:
            ds.source_product_root = str(final.parent)
            ds.source_files = " ".join(str(paths[m + "/" + res]) for m in MODELS)
            ds.ensemble_members = " ".join(
                m + ":" + paths[m + "/" + res].relative_to(final).parts[1] for m in MODELS
            )
            ds.n_ensemble_members = 5
            ds.product_statistic = "model_standard_deviation" if stat == "model_sd" else stat
    wet_path = cp.private_dir(work / "wet") / paths[res + "/wet"].name
    with nc.Dataset(base) as ds, nc.Dataset(wet_path, "w") as out:
        stride = GRIDS[res][1]
        for name in p.DIMS[1:]:
            var = ds[name]
            vec = var[:] if name == "depth" else var[::stride]
            out.createDimension(name, len(vec))
            coord = out.createVariable(name, var.dtype, (name,))
            coord.units = var.units
            coord[:] = vec
        out.source_hindcast = str(base)
        mask = out.createVariable("wet", "i1", p.DIMS[1:], zlib=True, complevel=1)
        mask.long_name = "Hindcast oxygen including leading top fills at coincident centres"
        for k, domain in enumerate(domains(ds, stride)):
            mask[k] = domain
    return result


# ==============================================================================
# Independent checks of support and statistics at each depth
# ==============================================================================
def domains(base, stride):
    # Only cells above the first valid donor are added. Interior gaps remain dry.
    """Yield the hindcast wet domain at each depth, including leading top fills."""
    first = np.full(base["o2"].shape[-2:], -1, dtype="i2")
    for k in range(len(base["depth"])):
        first[(first < 0) & np.isfinite(array(base["o2"], (0, k)))] = k
    for k in range(len(base["depth"])):
        yield ((first > k) | np.isfinite(array(base["o2"], (0, k))))[::stride, ::stride]


def check_stats(values, counts, mean, sd, wet):
    """Recompute count, mean and sample SD from the available members."""
    # Zero contributors leave both statistics missing. One supplies only the mean.
    n = np.isfinite(values).sum(axis=0)
    require(not n[~wet].any(), "Oxygen outside wet domain")
    expected = np.divide(np.nansum(values, axis=0), n, out=np.full(n.shape, np.nan), where=n > 0)
    ss = np.nansum((values - expected) ** 2, axis=0)
    sample = np.sqrt(np.divide(ss, n - 1, out=np.full(n.shape, np.nan), where=n > 1))
    np.testing.assert_array_equal(counts, n)
    np.testing.assert_allclose(mean, expected, atol=2e-5, rtol=1e-6)
    np.testing.assert_allclose(sd, sample, atol=2e-5, rtol=1e-6)
    return np.bincount(n[wet], minlength=6)


def validate_group(group, res, outputs, base, paths):
    """Check both support and statistics and return wet-cell counts by depth."""
    _, window, token = group
    stride = GRIDS[res][1]
    with ExitStack() as stack:

        def read(path):
            return stack.enter_context(nc.Dataset(path))

        ds = read(base)
        mask = read(outputs[res + "/wet"])
        axes(mask, ds, stride)
        members = [read(outputs[m + "/" + res]) for m in MODELS]
        fines = [read(outputs[m + "/0p05"]) for m in MODELS] if stride > 1 else []
        for source in members:
            axes(source, ds, stride)
        fields = []
        for stat in STATS:
            data = read(outputs[res + "/" + stat])
            axes(data, ds, stride)
            p.verify_time(data, window, token, True)
            var = data["model_count" if stat == "model_count" else "o2"]
            require(
                var.dimensions == p.DIMS
                and var.shape == members[0]["o2"].shape
                and var.oxygen_ensemble_support == "exclude_missing_change"
                and var.units == ("1" if stat == "model_count" else "mmol m-3")
                and data.n_ensemble_members == 5
                and p.FLAG not in data.variables
                and data.source_files.split() == [str(paths[m + "/" + res]) for m in MODELS],
                f"Invalid ensemble metadata {stat}",
            )
            fields.append(var)
        rows = []
        totals = np.zeros(len(members), dtype="i8")
        for k, wet in enumerate(domains(ds, stride)):
            ix = (0, k)
            np.testing.assert_array_equal(array(mask["wet"], k), wet)
            a = np.stack([array(m["o2"], ix) for m in members])
            totals += np.isfinite(a).sum(axis=(1, 2))
            for model, fine in enumerate(fines):
                np.testing.assert_array_equal(
                    np.isfinite(a[model]), np.isfinite(array(fine["o2"], ix)[::stride, ::stride])
                )
            hist = check_stats(a, *(array(v, ix) for v in fields), wet)
            rows.append(dict(depth=float(ds["depth"][k]), wet=int(wet.sum()), counts=hist.tolist()))
        require((totals > 0).all(), f"Empty member at {res}: {totals}")
        return rows
