"""Generate an offline comparison for three reference sites from compare.py outputs."""
import csv
import json
from pathlib import Path
import sys


def load(folder):
    def rows(name):
        with (folder / (name + ".csv")).open() as src:
            return list(csv.DictReader(src))

    def key(r):
        return ",".join(r[k] for k in ("lat", "lon", "slice", "depth_m"))

    sites = {("-10", "-91"), ("-35", "-80"), ("-55", "-79")}
    cases = {key(r): dict(stats=r, members=[]) for r in rows("ensembles")
             if (r["lat"], r["lon"]) in sites}
    for r in rows("members"):
        if key(r) in cases:
            cases[key(r)]["members"].append(r)
    if len(cases) != 72 or any(c["stats"]["n"] != "5" for c in cases.values()):
        raise ValueError("Reference sites require complete data")
    return {"cases": cases, "summary": {r["sample"]: r for r in rows("by_slice")}}


PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Oxygen correction · Five-model pilot</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f4f7f6;color:#102f40;font:16px/1.46 system-ui,sans-serif}
main{width:min(100% - 36px,980px);margin:4vh auto}h1{font-size:clamp(27px,4vw,43px);line-height:1.1;margin:.3em 0}
p{margin:.65em 0}small,label{font-weight:680;color:#126564}small{letter-spacing:.12em}
nav,.pair{display:grid;gap:14px;margin:22px 0}nav{grid-template-columns:2fr 1.3fr 1fr}
select{font:inherit;color:#102f40;background:white;border:1px solid #a6bfbe;border-radius:6px;padding:9px;
width:100%;margin-top:5px}.pair{grid-template-columns:1fr 1fr}
article{padding:14px 20px;border-radius:10px;background:white;border-top:4px solid var(--ink)}
article b{color:var(--ink);font-size:19px}strong{font-size:30px}section{background:white;border-radius:10px;padding:16px}
table{table-layout:fixed;border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th,td{padding:9px;text-align:right;
border-bottom:1px solid #e1eaeb}th:first-child,td:first-child{text-align:left}th{font-size:.92em}th:first-child{width:28%}
td{position:relative}i{position:absolute;bottom:1px;left:0;height:3px;width:calc(var(--w) * .91);background:var(--ink)}
.neg{color:#9e310d;font-weight:700}footer{color:#395461;font-size:14px;margin-top:16px}
#note{background:#def0e9;padding:12px;border-radius:6px}h2{margin:0;font-size:19px}
@media(max-width:680px){main{width:94%}nav,.pair{grid-template-columns:1fr;gap:8px}section{padding:8px}
th,td{padding:7px 2px;font-size:12px}tr>:first-child{max-width:78px;overflow-wrap:anywhere}select{font-size:16px}}
</style><main>
<small>METHOD TEST · EASTERN PACIFIC</small>
<h1>When oxygen falls below zero</h1>
<p>Two ways to handle a projected loss larger than the oxygen available. All values are in mmol/m³.</p>
<p>SSP5-8.5 · 2090–2100 compared with 2006–2014 · Five models</p>
<nav><label>Location<select id="loc"><option value="-10,-91">Off Peru · 10°S, 91°W</option>
<option value="-35,-80">Central Chile · 35°S, 80°W</option><option value="-55,-79">Southern Chile · 55°S, 79°W</option></select></label>
<label>Time of year<select id="time"><option value="annual">Annual</option><option value="month_01">January</option>
<option value="season_DJF">Dec–Feb</option><option value="season_MAM">Mar–May</option>
<option value="season_JJA">Jun–Aug</option><option value="season_SON">Sep–Nov</option></select></label>
<label>Depth<select id="depth"><option value="318.127">318 m</option><option value="380.213">380 m</option>
<option value="453.938">454 m</option><option value="541.089">541 m</option></select></label></nav>
<div aria-live="polite"><p id="note"></p><div class="pair">
<article style="--ink:#99500d"><b>Floor at zero</b><p id="floor"></p>
Keep every nonnegative sum. Set negative sums to zero and flag them.</article>
<article style="--ink:#08736c"><b>Limit the decline</b><p id="limit"></p>
Apply the model’s percentage loss when the hindcast starts lower than the model. This can also change positive sums.</article>
</div><section><h2>Oxygen by model</h2>
<table><thead><tr><th>Model</th><th>Change</th><th>Raw sum</th><th>Floor</th><th>Limited</th></tr></thead>
<tbody id="rows"></tbody></table>
<p>Raw sum = hindcast + converted model change. Bars share one scale within this table. SD measures spread across models.</p>
</section><footer><b>Across all sampled locations and depths for this time of year</b><p id="coverage"></p>
These examples use completed model fields from GRIT. An imposed zero does not establish anoxia.
Neither method has been validated for management decisions.</footer></div></main>
<script>
const data=__DATA__, el=id=>document.getElementById(id), fmt=x=>Number(x).toFixed(2);
function draw(){
 const time=el('time').value, {stats:s,members:m}=data.cases[[el('loc').value,time,el('depth').value].join(',')];
 const scale=Math.max(...m.flatMap(r=>[+r.floored,+r.limited]),0.001);
 el('note').textContent='Historical hindcast '+fmt(m[0].baseline)+' mmol/m³. '+s.below_zero+
 ' of 5 raw sums fall below zero. '+
 (+s.changed_nonnegative ? 'The limited method changes '+s.changed_nonnegative+' additional results.'
 : 'Both methods agree on the remaining values.');
 const card=k=>'<strong>'+fmt(s[k+'_mean'])+'</strong> mean &nbsp; · &nbsp; '+fmt(s[k+'_sd'])+' SD';
 el('floor').innerHTML=card('floored'); el('limit').innerHTML=card('limited');
 const bar=(v,c)=>'<td>'+fmt(v)+'<i style="--w:'+100*v/scale+'%;--ink:'+c+'"></i></td>';
 el('rows').replaceChildren();
 for(const r of m){
  const tr=el('rows').insertRow(); tr.insertCell().textContent=r.model;
  tr.insertCell().textContent=fmt(r.delta); const raw=tr.insertCell();raw.textContent=fmt(r.raw);
  if(+r.raw<0)raw.className='neg';
  tr.insertAdjacentHTML('beforeend',bar(r.floored,'#b46618')+bar(r.limited,'#08736c'));
 }
 const a=data.summary[time];
 el('coverage').textContent=a.negative+' of '+a.paired+' paired model results fell below zero. The limited method changed '+
 a.changed_nonnegative+' additional nonnegative results. These counts describe the sample only.';
}
document.querySelectorAll('select').forEach(s=>s.onchange=draw);draw();
</script></html>"""

if __name__ == "__main__":
    root = Path(sys.argv[1])
    payload = json.dumps(load(root), separators=(",", ":")).replace("<", r"\u003c")
    (root / "comparison.html").write_text(PAGE.replace("__DATA__", payload), encoding="utf-8")
