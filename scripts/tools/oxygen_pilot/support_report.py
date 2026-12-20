"""Render an offline comparison from the two regional support grids and donor audit."""
import argparse
from html import escape
from pathlib import Path

import pandas as pd


def table(headers, rows):
    labels = "".join(f"<th scope='col'>{label}</th>" for label in headers)
    body = "".join("<tr>"+"".join(f"<td>{value}</td>" for value in row)+"</tr>" for row in rows)
    return f"<div class='scroll'><table><thead><tr>{labels}</tr></thead><tbody>{body}</tbody></table></div>"


def comparison(frame, label):
    totals = frame.sum()
    wet = int(totals.wet)
    before = 5*wet
    reduced = frame[frame.reduced > 0]
    deepest = frame[frame.wet > 0].iloc[-1]
    counts = ["n0", "n1", "n2", "n3", "n4", "n5"]
    if not (frame[counts].sum(axis=1) == frame.wet).all():
        raise ValueError("Wet-cell totals disagree")
    if not ((frame.wet - frame.n5) == frame.reduced).all():
        raise ValueError("Expected a five-member reference over the wet area")
    def cells(row):
        colors = ["#b43d29", "#e4a451", "#d2d8d2", "#8ebfb8", "#3a958f", "#055a60"]
        bar = "".join(f"<i style='background:{c};width:{100*row[k]/row.wet:.6f}%'></i>"
                      for k,c in zip(counts, colors))
        return [f"{row.depth_m:,.2f}", f"{int(row.wet):,}", f"<span class='bar'>{bar}</span>",
                *(f"{int(row[k]):,}" for k in counts)]
    headers = ["Depth (m)", "Wet cells", "Contributors", "0", "1", "2", "3", "4", "5"]
    return f"""<section class='{label}'>
    <div class='numbers'><div><b>{int(totals.excluded):,}</b>of {before:,} model values excluded</div>
    <div><b>{int(totals.n0):,}</b>wet cells without a projection</div>
    <div><b>{int(totals.n1):,}</b>wet cells with one model</div></div>
    <p>At <strong>{deepest.depth_m:,.0f} m</strong>, the deepest wet level, {int(deepest.n0):,}
    of {int(deepest.wet):,} cells have no projection and {int(deepest.n1):,} have one.
    The previous count was five in every wet cell.</p>
    <p>Where the count fell and a projection remained, the largest shift in the mean was
    <strong>{reduced.mean_abs_max.max():.2f} mmol/m³</strong>. The largest change in sample
    standard deviation where it could still be calculated was {reduced.sd_abs_max.max():.2f} mmol/m³.</p>
    <h3>Depths where the model count changed</h3>
    <p class='note'>Each row counts grid cells by the number of contributing models.
    The bars run from zero on the left to five on the right.</p>
    {table(headers, (cells(row) for _,row in reduced.iterrows()))}
    </section>"""


def render(root):
    if not (root/"COMPLETE").is_file():
        raise ValueError("Await successful publication before rendering")
    source = pd.read_csv(root/"donors.csv")
    grids = [pd.read_csv(root/f"comparison-{res}.csv") for res in ("0p05", "0p25")]
    surface = source[source.depth_m == source.depth_m.min()]
    assert len(surface) == 5 and (surface.direct == 0).all()
    assert grids[0].excluded.sum() == source.unsupported.sum()
    shallow = source[source.depth_m < 542]
    borrowed = source[(source.depth_m < 10) & (source.vertical > 0)]
    assert (borrowed.donor_max <= 10).all()
    assert not source.donor_gt10m.sum()
    mpi = borrowed[borrowed.model.str.startswith("MPI-")]
    assert len(mpi) == 10 and (mpi.donor_min.round(2) == 6.44).all()
    assert (mpi.donor_max == mpi.donor_min).all() and (mpi.vertical == mpi.wet).all()
    donor_rows = []
    for row in surface.itertuples():
        donor_rows.append([escape(row.model), f"{row.wet:,}", f"{row.vertical:,}",
                           f"{row.donor_median:.2f}", f"{row.propagated:,}", f"{row.unsupported:,}"])
    html = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Oxygen projections · Ecuador and Peru</title>
<style>
*{box-sizing:border-box}body{background:#f4f8f6;color:#123143;font:16px/1.5 system-ui,sans-serif;margin:0}
main{max-width:1100px;padding:32px 4%;margin:auto}header{letter-spacing:.13em;font-size:.83em;color:#08625b;font-weight:750}
h1{font-size:clamp(2em,5vw,3.3em);line-height:1.06;letter-spacing:-.04em;margin:.45em 0}
h2{margin:0 0 8px;letter-spacing:-.025em}h3{margin:26px 0 0}.note,footer{font-size:.9em;color:#496471}
article{background:white;border:1px solid #cedeD9;border-radius:14px;padding:24px;margin:22px 0}
.numbers{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin-top:20px}
.numbers div{padding:14px;background:#e7f4ef;border-radius:8px;font-size:.9em}b{display:block;font-size:2em;color:#055a60}
.scroll{overflow:auto}table{border-collapse:collapse;width:100%;font-size:.89em;font-variant-numeric:tabular-nums}
th,td{border-bottom:1px solid #dce7e5;text-align:right;padding:9px 6px;white-space:nowrap}
td:first-child,th:first-child{text-align:left}th{color:#3b5b68;font-size:.92em}
.bar{display:flex;width:100%;min-width:110px;height:12px;overflow:hidden;border-radius:3px}
input{accent-color:#055a60}label{padding-right:24px;cursor:pointer;font-weight:600}
#fine:checked~.coarse,#coarse:checked~.fine{display:none}
@media(max-width:600px){article{padding:14px}.numbers{grid-template-columns:1fr}}
</style><main><header>ECUADOR &amp; PERU · DISSOLVED OXYGEN · REGIONAL PILOT</header>
<h1>How many models support each projection?</h1>
<p>SSP5-8.5 for 2090–2100, relative to 2006–2014. When no model change could be found,
the earlier calculation kept historical oxygen and counted it as a projection.
The pilot removes those contributions and keeps genuine zero changes.</p>
<article><h2>Where coverage changes</h2>
<p>With one model, the mean equals that model’s projection. The sample standard deviation
requires at least two models. With no models, both statistics are missing.</p>
<input type="radio" name="grid" id="fine" checked><label for="fine">0.05° grid</label>
<input type="radio" name="grid" id="coarse"><label for="coarse">0.25° grid</label>"""
    html += comparison(grids[0], "fine") + comparison(grids[1], "coarse")
    html += """</article><article><h2>What supplies the surface change?</h2>
    <p>At the 0.494 m target, all five models borrow information. The table shows
    which deeper levels supply the change on the fine grid. Some coastal gaps
    use nearby filled values and cannot be assigned a single depth.</p>"""
    html += table(["Model", "Wet cells", "From below", "Median depth (m)", "From neighbours", "Excluded"],
                  donor_rows)
    html += f"""<p>In the upper 541 m, {shallow.unsupported.sum():,} of {shallow.wet.sum():,} values
    had no usable change. A high count does not establish direct coverage at the exact target depth.</p>
    <p>Both MPI models reuse the 6.44 m change for the first five levels, down to 5.08 m.
    Their first native layer spans 0–12 m. The other models’ first layer spans roughly 0–1 m.
    The target sits inside each model’s top layer but above its centre.</p>
    <p><strong>For planning,</strong> label the upper layer “near-surface oxygen”. Show the number of
    models alongside the mean, flag single-model results and leave the model spread blank where
    fewer than two contribute.</p></article>
    <footer>94°W–74°W · 19°S–3°N · 50 depth levels · Job {escape((root/"COMPLETE").read_text().strip())}.
    Counts pool horizontal cells and depths within the evaluation region, excluding the buffer.
    They do not represent ocean volume or observations. This pilot uses limited fractional decline
    and retains reachable coastal and shallow fills.</footer></main></html>"""
    (root/"review.html").write_text(html, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    render(parser.parse_args().root)
