"""Build an offline three-method scorecard using only the paired pilot outputs."""
import csv
import json
from pathlib import Path
import sys

from validate_history import SLICES

METHODS = ("floor", "limited", "negative_only")


def read(folder, name):
    with (folder / (name+".csv")).open() as f:
        return list(csv.DictReader(f))


def data(folder):
    obs = {}
    for r in read(folder, "oxygen_observations/scores"):
        if r["weighting"] != "balanced":
            continue
        tab = obs.setdefault(r["source"]+"_"+r["frequency"], {})
        tab[r["panel"]] = [int(r["n"]), *[float(r[k+"_mae"]) for k in METHODS]]
        if r["panel"] == "affected":
            tab["platforms"] = int(r["platforms"])
    hist = {}
    for r in read(folder, "oxygen_history/ensemble"):
        if r["panel"] not in {"all", "any_negative", "baseline_lt20", "changed_positive_only"}:
            continue
        tab = hist.setdefault(r["split"]+"_"+r["period"], {})
        if r["method"] in METHODS:
            row = tab.setdefault(r["panel"], [int(r["n"]), None, None, None])
            row[1+METHODS.index(r["method"])] = float(r["mae"])
    future = {r["sample"]: r for r in read(folder, "oxygen_pilot/by_slice")}
    return dict(obs=obs, hist=hist, future=future, boundaries=read(folder, "boundaries"),
                times=list(SLICES))


PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Oxygen · Three correction methods</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f2f6f5;color:#102f41;font:16px/1.45 system-ui,sans-serif}
main{max-width:1020px;padding:0 18px;margin:32px auto}small{letter-spacing:.12em;color:#106b60;font-weight:750}
h1{font-size:clamp(27px,4vw,42px);line-height:1.13;margin:10px 0 14px}h2{font-size:22px;margin:0 0 6px}
p{margin:6px 0 12px}.cards,.pair,nav{display:grid;gap:14px;grid-template-columns:repeat(3,1fr);margin:16px 0}
article,section{border-radius:12px;background:white;padding:18px;border:1px solid #d5e1e1}
article{border-top:4px solid var(--color)}article b{color:var(--color);display:block;margin-bottom:6px}
section{margin:18px 0}.pair{grid-template-columns:1fr 1fr;align-items:center}
label{font-size:14px;font-weight:700;color:#375667}
select{display:block;width:100%;font:inherit;font-size:16px;background:white;color:#112f44;border:1px solid #9cb5bf;
border-radius:7px;padding:9px;margin-top:4px}nav{grid-template-columns:1fr 1.25fr 1fr}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{border-bottom:1px solid #e0e9e8;padding:9px;text-align:right}th{font-size:14px}th:first-child,td:first-child{text-align:left}
td+td{font-weight:620}#message{background:#e3f3ed;border-radius:8px;padding:12px 14px;margin:16px 0 2px}
.sub,footer{font-size:14px;color:#45626d}svg{display:block;width:100%;max-height:290px}
#edge{max-width:100%}#facts{font-size:15px;color:#35525e}#values{margin:8px 0}
@media(max-width:700px){main{padding:0 10px;margin:18px auto}.cards,.pair,nav{grid-template-columns:1fr;gap:8px}
article,section{padding:12px}th,td{font-size:12px;padding:8px 2px}table{table-layout:fixed}
th:first-child{width:32%}td{overflow-wrap:anywhere}#scores th:nth-child(2){width:11%}article{font-size:14px}}
</style>
<main><small>EASTERN PACIFIC · FIVE-MODEL PILOT</small>
<h1>What happens when oxygen crosses zero?</h1>
<p>The starting estimate adds each model’s oxygen change to the historical hindcast. Compare three ways to handle a decline before averaging the five models.</p>
<div class="cards">
<article style="--color:#a24b13"><b>Floor at zero</b>Set negative sums to zero. Flag these zeroes so they can be distinguished from measured anoxia.</article>
<article style="--color:#0b7168"><b>Limited decline</b>Transfer the percentage loss when the model starts above the hindcast and predicts a decline. This can change positive sums.</article>
<article style="--color:#5a469e"><b>Negative only</b>Transfer the same percentage loss only if the sum is below zero. Keep every positive sum and exact zero.</article></div>
<section><h2 id="title">Validation</h2>
<nav><label>Comparison<select id="view"><option value="obs">Observations</option><option value="hist">Hindcast</option>
<option value="future">Projections</option></select></label>
<label>Sample<select id="source"></select></label><label>Time of year<select id="time"></select></label></nav>
<p id="about"></p><table id="scores"><thead><tr><th>Sample</th><th>n</th><th>Floor</th><th>Limited</th><th>Negative only</th></tr></thead>
<tbody id="results"></tbody></table><p id="message" aria-live="polite"></p></section>
<section><h2>What changes between neighboring locations?</h2>
<p id="facts"></p><div class="pair"><div><label>Projected pair · SSP5-8.5, 2090–2100<select id="edge"></select></label>
<table id="values"><thead><tr><th>Oxygen</th><th id="west"></th><th id="east"></th></tr></thead><tbody id="points"></tbody></table>
<p class="sub">The raw sum shows the converted addition before correction. Each line links samples from the same model and depth.</p></div>
<svg viewBox="0 0 400 252" role="img" aria-label="Change from west to east for each method" id="chart"></svg></div>
<p id="direction"></p>
<p class="sub">A simple example shows the cutoff. With a hindcast of 2 and a historical model value of 10, a model loss of 2.00 gives zero. A slightly larger loss of 2.01 gives 1.598 under the negative-only rule.</p></section>
<footer>Units are mmol/m³. These results cover a selected sample of the eastern Pacific. Repeated profiles, seasons and depths are related.
The negative-only rule was proposed after inspecting the earlier comparisons. These checks reuse the same evidence.
No production change was made.</footer></main>
<script>
const d=__DATA__, el=k=>document.getElementById(k), num=x=>Number(x).toFixed(3);
const sources={obs:{Argo1:'Argo · good',Argo2:'Argo · probably good',M90:'METEOR M90 · CTD',M91:'METEOR M91 · bottles',GP16:'GP16 · interpolated'},
hist:{primary:'2006–09 → 2011–14',early:'2006–08 → 2009–11',late:'2009–11 → 2012–14'},future:{ssp585:'SSP5-8.5 · 2090–2100'}};
const names={month:'Monthly',season:'Seasonal',annual:'Annual',DJF:'Dec–Feb',MAM:'Mar–May',JJA:'Jun–Aug',SON:'Sep–Nov'};
function timeName(k){let t=k.replace('season_','');return names[t]||new Date(2010,Number(t.slice(-2))-1,1).toLocaleString('en',{month:'long'})}
function fill(id,entries){el(id).replaceChildren(...entries.map(([k,n])=>new Option(n,k)))}
function change(){
 const view=el('view').value;
 fill('source',Object.entries(sources[view]));
 const times=view==='obs'?['month','season','annual']:view==='hist'?d.times:Object.keys(d.future);
 fill('time',times.map(t=>[t,timeName(t)]));draw()
}
function draw(){
 const v=el('view').value, t=el('time').value, k=el('source').value+'_'+t;
 const future=v==='future', a=future?d.future[t]:d[v][k], rows=[];
 function add(label,r){if(r)rows.push('<tr><td>'+label+'</td><td>'+r[0]+'</td>'+r.slice(1).map(x=>'<td>'+num(x)+'</td>').join('')+'</tr>')}
 el('title').textContent=future?'Projected oxygen at affected sites':'Mean absolute error · lower is better';
 if(future){
  el('about').textContent='Across '+a.affected+' of '+a.complete+' complete five-model groups, at least one raw result was negative. Values below are projections, not validation errors.';
  for(const m of ['mean','sd']) add(m==='mean'?'Ensemble mean':'Average sample SD',[a.affected,...['floored','limited','negative_only'].map(x=>a[x+'_'+m])]);
  el('message').textContent='Negative only corrects '+a.negative+' of '+a.paired+' valid model results. Limited decline also changes '+a.changed_nonnegative+' nonnegative results.';
 }else{
  el('about').textContent=v==='obs'?'2011–2014 profiles compared with estimates from a 2006–2009 baseline. Repeats are grouped by cell, depth and year-month. GP16 uses interpolated inputs by cast.':'The later hindcast period is held out for scoring. Each row scores the average of five models.';
  add('Individual negative sums',a.negative_members);add('Affected means',a.affected||a.any_negative);
  add('All means',a.all);add('Baseline below 20',a.baseline_lt20);add('Measured below 1',a.observed_lt1);
  add('Other changed model values',a.changed_nonnegative);add('Changed means without negatives',a.changed_positive_only);
  el('message').textContent=(v==='obs'?(a.affected?'Affected results come from '+a.platforms+(k.startsWith('Argo')?' Argo '+(a.platforms===1?'float. ':'floats. '):' cruise. '):'No negative sums matched this sample. '):'')+
  'An affected mean includes at least one negative raw sum. The two fractional methods agree on negative sums, but can differ for the other members.';
 }
 el('results').innerHTML=rows.join('');
}
const colors=['#536e78','#a24b13','#0b7168','#5a469e'],labels=['Raw sum','Floor','Limited','Negative only'];
function plot(){
 const r=d.boundaries[el('edge').value],rows=['raw','floored','limited','negative_only'].map(k=>[+r[k+'_west'],+r[k+'_east']]);
 const low=Math.min(0,...rows.flat()), high=Math.max(...rows.flat()), y=x=>213-(x-low)*183/(high-low||1);
 const west=Math.abs(r.west)+'°W',east=Math.abs(r.east)+'°W';
 el('west').textContent=west;el('east').textContent=east;
 el('points').innerHTML=rows.map(([a,b],i)=>'<tr style="color:'+colors[i]+'"><td>'+labels[i]+'</td><td>'+num(a)+'</td><td>'+num(b)+'</td></tr>').join('');
 const lines=[low,0,high].filter(t=>t!==0||Math.min(y(low)-y(0),y(0)-y(high))>17).map(t=>'<path stroke="#afc5cb" d="M51 '+y(t)+'H367"/><text x="45" text-anchor="end" y="'+(y(t)+4)+'">'+t.toFixed(2)+'</text>').join('');
 el('chart').innerHTML='<g font-size="13" fill="#345563">'+lines+
 rows.map(([a,b],i)=>'<path d="M75 '+y(a)+'L345 '+y(b)+'" stroke="'+colors[i]+'" stroke-width="'+[3,5,4,3][i]+'" stroke-dasharray="'+['4 4','none','none','10 4'][i]+'"/>').join('')+
 '<text x="75" y="241" text-anchor="middle">'+west+'</text><text x="345" y="241" text-anchor="middle">'+east+'</text></g>';
 el('direction').textContent=+r.negative_only_reversed?'Here the negative-only rule reverses the west-to-east direction of the raw change.':'Here the negative-only rule preserves the direction of the raw change.';
}
d.boundaries.sort((a,b)=>Math.abs(b.negative_only_change)-Math.abs(a.negative_only_change));
const annual=d.boundaries.filter(r=>r.period==='annual');
el('facts').textContent='The negative-only rule reversed the raw west-to-east ordering in '+annual.filter(r=>+r.negative_only_reversed).length+' of '+annual.length+' annual pairs spanning zero. The cutoff can cause a sudden jump.';
fill('edge',d.boundaries.map((r,i)=>[i,timeName(r.period)+' · '+r.model+' · '+Math.abs(r.lat)+'°S · '+Math.round(r.depth)+' m · '+Math.abs(r.west)+'–'+Math.abs(r.east)+'°W']));
el('edge').value=d.boundaries.indexOf(annual[0]);el('edge').onchange=plot;
el('view').onchange=change;el('source').onchange=el('time').onchange=draw;change();plot();
</script></html>"""


if __name__ == "__main__":
    root = Path(sys.argv[1])
    payload = json.dumps(data(root), separators=(",", ":"), allow_nan=False)
    (root/"compare.html").write_text(PAGE.replace("__DATA__", payload), encoding="utf-8")
