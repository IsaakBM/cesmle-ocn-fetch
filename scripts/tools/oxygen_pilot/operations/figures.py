#!/usr/bin/env python3
# ==============================================================================
#  Prepare oxygen comparisons, coverage plots and chlorophyll diagnostics
#
#  This code was created by Isaac Brito-Morales
#  (ibrito@conservation.org)
#
#  Please do not distribute or reuse without permission.
#  NO GUARANTEES THAT THIS CODE IS CORRECT.
#  Use at your own risk. Caveat emptor.
#
#  Purpose:
#    - Capture the existing Pacific section before replacing a validated group
#    - Keep unsupported wet cells separate from dry cells in coverage reports
#    - Produce PNG and PDF figures from compact local data
#
#  Usage
#    python3 operations/figures.py --help
#    The capture command requires netCDF4. Rendering also uses Matplotlib.
# ==============================================================================

"""Review figures for the data paper. Maps are diagnostic samples of the source grid."""

import argparse
from pathlib import Path
import csv
import json

import netCDF4 as nc
import numpy as np

from common import HERE, UK, b, p, cp, folder, receipt, private_out, require, check_coverage

# ==============================================================================
# Capture prior and validated fields before promotion
# ==============================================================================


def section(ds):
    """Use non-overlapping two-degree bands with cosine-latitude weights."""
    lon, lat, z = [np.asarray(ds[axis][:]) for axis in ("lon", "lat", "depth")]
    lonidx = np.flatnonzero((lon >= -100) & (lon <= -68))
    require(lonidx.size > 1 and len(z) == 50, "Expected the global depth grid")
    x = slice(lonidx[0], lonidx[-1] + 1)
    rows = []
    for north in (0, -20):
        yi = np.flatnonzero((lat <= north) & (lat > north - 2))
        require(yi.size > 0, "Pacific band outside grid")
        weights = np.cos(np.deg2rad(lat[yi]))[:, None]
        v = b.array(ds["o2"], (0, slice(None), slice(yi[0], yi[-1] + 1), x))
        denom = (weights * np.isfinite(v)).sum(axis=1)
        rows.append(
            np.divide(
                np.nansum(v * weights, axis=1),
                denom,
                out=np.full_like(denom, np.nan),
                where=denom > 0,
            )
        )
    return np.stack(rows)


def capture(i, out):
    require(
        not (folder(i) / "published.json").exists(), "Capture the prior ensemble before promotion"
    )
    report = receipt(i, False)
    check_coverage(report, HERE / "trial" if i == 8 else None)
    group = b.GROUPS[i]
    work = Path(cp.load(folder(i) / "workspace.json")["path"])
    before = cp.load(folder(i) / "intent.json")["before"]
    base = p.inputs((UK, *group))["base"]
    prior = b.targets(p.SB5, group)["0p05/model_mean"]
    files = {"hindcast": base, "original": prior}
    for key in (*b.STATS, "wet"):
        files[key] = p.one(work / "0p05" / key)
    hashes = {
        "original": before["0p05/model_mean"][1],
        "hindcast": cp.load(folder(i) / "intent.json")["inputs"]["input_sha256"][str(base)],
    }
    hashes.update({k: report["outputs"]["0p05/" + k] for k in (*b.STATS, "wet")})
    data = dict(group=" / ".join((*group[:2], group[2] or "whole window")), job=report["job"])
    with nc.Dataset(base) as ds:
        lon, lat, z = [np.asarray(ds[n][:]) for n in ("lon", "lat", "depth")]
        ks = [int(np.argmin(abs(z - request))) for request in (0, 100, 300, 500)]
        data.update(
            x=lon[(lon >= -100) & (lon <= -68)], z=z, lon=lon[::10], lat=lat[::10], depths=z[ks]
        )
        for name, path in files.items():
            stamp = cp.fingerprint(path)
            require(stamp[1] == hashes[name], "Changed product " + name)
            with nc.Dataset(path) as src:
                b.axes(src, ds, 1)
                field = name if name in ("model_count", "wet") else "o2"
                if field == "o2":
                    require(src[field].units == "mmol m-3", "Review units")
                if name in ("hindcast", "original", "model_mean"):
                    data[name] = section(src)
                if name in (*b.STATS, "wet"):
                    data[name + "_maps"] = np.stack(
                        [
                            b.array(
                                src[field],
                                (k, slice(None, None, 10), slice(None, None, 10))
                                if field == "wet"
                                else (0, k, slice(None, None, 10), slice(None, None, 10)),
                            )
                            for k in ks
                        ]
                    )
            require(stamp[0] == cp.signature(path), "Input changed while sampling")
    np.savez_compressed(out / "oxygen.npz", **data, sources=json.dumps(hashes))


# ==============================================================================
# Figure layout
# ==============================================================================


def save(fig, dest):
    for suffix in (".png", ".pdf"):
        fig.savefig(dest.with_suffix(suffix), dpi=200, bbox_inches="tight")
    plt.close(fig)


def render(data, out):
    for j, band in enumerate(("0–2°S", "20–22°S")):
        fig, axes = plt.subplots(1, 3, figsize=(14, 4.4), layout="constrained", sharey=True)
        fig.suptitle(f"Eastern Pacific oxygen   •   {band}   /   {data['group']}", fontsize=15)
        for ax, key, title in zip(
            axes,
            ("hindcast", "original", "model_mean"),
            ("Hindcast 2006–2014", "Original ensemble", "Corrected ensemble"),
        ):
            values = data[key][j]
            x, z = data["x"], data["z"]
            ax.set_facecolor("#e0e6e7")
            mesh = ax.pcolormesh(
                x, z, values, vmin=0, vmax=330, cmap="viridis", shading="nearest", rasterized=True
            )
            ax.contour(x, z, values, levels=[50, 100], colors="white", linewidths=[1.1, 0.55])
            ax.set(title=title, xlabel="Longitude (°E)", ylim=(550, 0))
        axes[0].set_ylabel("Depth (m)")
        fig.colorbar(
            mesh,
            ax=axes,
            location="bottom",
            shrink=0.65,
            label="Oxygen (mmol m⁻³)   •   white contours at 50 and 100",
        )
        save(fig, out / f"pacific-{j + 1}")
    for k, z in enumerate(data["depths"]):
        fig, axes = plt.subplots(3, 1, figsize=(10, 12), layout="constrained")
        fig.suptitle(f"{data['group']}   /   {z:.1f} m    •    0.5° sample", fontsize=15)
        for ax, key, title, cmap, limit in zip(
            axes,
            b.STATS,
            ("Contributing models", "Oxygen (mmol m⁻³)", "Sample SD (mmol m⁻³)"),
            ("cividis", "viridis", "magma"),
            (5, 330, None),
        ):
            field = np.where(data["wet_maps"][k] == 1, data[key + "_maps"][k], np.nan)
            im = ax.pcolormesh(
                data["lon"], data["lat"], field, cmap=cmap, vmin=0, vmax=limit, rasterized=True
            )
            ax.set(title=title, facecolor="#e5e8e9", ylabel="Latitude (°N)")
            fig.colorbar(im, ax=ax, shrink=0.8)
        axes[-1].set_xlabel("Longitude (°E)")
        save(fig, out / f"global-{k + 1}")


# ==============================================================================
# Historical holdout and coverage records from the completed trial
# ==============================================================================


def summary(out):
    fig, axes = plt.subplots(1, 2, figsize=(11, 5), layout="constrained")
    fig.suptitle("Model support by depth   /   SSP5-8.5, 2090–2100", fontsize=16)
    for ax, grid in zip(axes, b.GRIDS):
        with (HERE / "trial" / f"coverage-{grid}.csv").open() as f:
            rows = list(csv.DictReader(f))
        z = np.array([float(row["depth_m"]) for row in rows])
        vals = np.array(
            [[int(row["n" + str(n)]) / int(row["wet"]) * 100 for row in rows] for n in range(6)]
        )
        ax.plot(vals[0], z, label="No projection", color="#bd572d", lw=2.4)
        ax.plot(vals[0] + vals[1], z, label="No sample SD", color="#16676b", lw=2.4)
        ax.set_xscale("symlog", linthresh=0.001)
        ax.set_xticks([0, 0.001, 0.01, 0.1, 1], ["0", "0.001", "0.01", "0.1", "1"])
        ax.set(
            yscale="log",
            ylim=(6300, 0.45),
            title=grid.replace("p", ".") + "° grid",
            xlabel="Share of wet cells (%)",
            xlim=(0, 1),
        )
        ax.grid(alpha=0.2)
        ax.legend(loc="upper right", frameon=False)
    axes[0].set_ylabel("Depth (m, log scale)")
    fig.supxlabel(
        "Global trial 1365755   •   unweighted wet cells at each depth   •   log scale above 0.001%",
        fontsize=10,
    )
    save(fig, out / "trial-support")
    with (HERE / "trial" / "ensemble.csv").open() as f:
        rows = list(csv.DictReader(f))
    fig, axes = plt.subplots(1, 2, figsize=(10, 4), layout="constrained")
    fig.suptitle("Oxygen holdout   /   2006–2009 baseline, 2011–2014 target", fontsize=15)
    for ax, panel, title in zip(
        axes,
        ("all", "any_negative"),
        ("All five-model means", "At least one negative additive result"),
    ):
        records = {
            v["method"]: v
            for v in rows
            if v["panel"] == panel and v["period"] == "annual" and v["split"] == "primary"
        }
        bars = ax.barh(
            ["Unchanged", "Floor", "Limited"],
            [float(records[k]["mae"]) for k in ("unchanged", "floor", "limited")],
            color=["#607886", "#bf663c", "#117775"],
        )
        ax.bar_label(bars, fmt="%.2f", padding=4)
        ax.set(
            title=title + " (n = " + records["limited"]["n"] + ")",
            xlabel="Mean absolute error (mmol m⁻³)",
        )
        ax.margins(x=0.15)
        ax.invert_yaxis()
    save(fig, out / "historical-holdout")


def chl(folder, out):
    paths = sorted(folder.glob("chl-*-0p*.json"))
    require(paths, "No chlorophyll reports")
    for path in paths:
        result = json.loads(path.read_text())
        if result["status"] != "PASS":
            print("[SKIP]", path, result["status"])
            continue
        rows = result["values"]
        fig, ax = plt.subplots(figsize=(7, 5), layout="constrained")
        ax.plot([v["qc_zero"] for v in rows], [v["depth"] for v in rows], color="#117775", lw=2)
        ax.invert_yaxis()
        ax.set(
            title="UKESM chlorophyll   /   " + " ".join(result["group"]) + " " + path.stem[-4:],
            xlabel="Grid cells with a zero QC flag",
            ylabel="Depth (m)",
        )
        save(fig, out / path.stem)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("capture", "render", "summary", "chlorophyll"))
    parser.add_argument("out", type=Path)
    parser.add_argument("--index", type=int, default=8)
    parser.add_argument("--input", type=Path)
    args = parser.parse_args()
    dest = private_out(args.out)
    if args.mode == "capture":
        require(0 <= args.index < len(b.GROUPS), "Invalid index")
        capture(args.index, dest)
    else:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        plt.rcParams.update(
            {
                "font.size": 10,
                "axes.spines.top": False,
                "axes.spines.right": False,
                "text.color": "#132f42",
                "axes.titlecolor": "#132f42",
            }
        )
        if args.mode == "summary":
            summary(dest)
        elif args.mode == "chlorophyll":
            chl(args.input, dest)
        else:
            with np.load(args.input, allow_pickle=False) as data:
                render(data, dest)
