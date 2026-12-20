"""Render the paired comparisons offline from scores.csv."""
import csv
import json
from pathlib import Path
import sys

PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Oxygen validation against observations</title>
<style>
*{box-sizing:border-box}body{font:16px/1.45 system-ui,sans-serif;color:#113147;background:#f4f8f6;margin:0}
main{margin:28px auto;max-width:960px;padding:0 16px}h1{font-size:clamp(28px,4vw,40px);line-height:1.14;margin:8px 0 12px}
small,label{color:#08685e;font-weight:700}small{letter-spacing:.1em}nav,.grid{display:grid;gap:14px;margin:20px 0}
nav{grid-template-columns:1.4fr 1fr 1.3fr}select{font:inherit;background:white;color:#123246;display:block;
width:100%;margin:6px 0;border:1px solid #abc6be;border-radius:6px;padding:8px}
.grid{grid-template-columns:1fr 1fr}section{padding:18px;background:white;border:1px solid #cee0db;border-radius:12px}
h2{font-size:19px;margin:0 0 6px}p{margin:.5em 0}.bar{display:grid;grid-template-columns:95px 1fr 58px;
font-variant-numeric:tabular-nums;align-items:center;margin:14px 0;font-size:15px}.bar b{text-align:right}
i{height:15px;border-radius:2px}.note,footer{font-size:14px;color:#405b6a}
#info{background:#dcf0e9;padding:12px;border-radius:8px}
table{width:100%;border-collapse:collapse;font-size:15px;font-variant-numeric:tabular-nums}
th,td{text-align:right;padding:9px 4px;border-bottom:1px solid #dce6e4}th:first-child,td:first-child{text-align:left}
footer{margin:20px 0}a{color:#08685e}
@media(max-width:720px){nav,.grid{grid-template-columns:1fr;gap:8px}main{padding:0 10px}
th,td{font-size:12px;padding:7px 2px}section{padding:12px}table{table-layout:fixed}th:first-child{width:32%}}
</style>
<main><small>EASTERN PACIFIC · 2011–2014</small>
<h1>How close are the estimates to measured oxygen?</h1>
<p>Five historical models transfer changes from 2006–2009 to 2011–2014. The comparison uses measurements from floats and ships. Shorter bars mean smaller average absolute errors in mmol/m³.</p>
<nav><label>Observations<select id="source"><option value="Argo1">Argo · good</option><option value="Argo2">Argo · probably good</option>
<option value="M90">METEOR M90 · sensor</option><option value="M91">METEOR M91 · bottles</option>
<option value="GP16">GP16 · interpolated</option></select></label>
<label>Model estimates<select id="freq"><option value="month">Monthly</option><option value="season">Seasonal</option>
<option value="annual">Annual</option></select></label>
<label>Matching &amp; weighting<select id="weight"></select></label></nav>
<div id="info" aria-live="polite"></div>
<div class="grid"><section id="member"></section><section id="ensemble"></section></div>
<section><h2>Other comparisons</h2><p class="note">Errors in mmol/m³. Unchanged uses the earlier hindcast alone.</p>
<table><thead><tr><th>Sample</th><th>Count</th><th>Unchanged</th><th>Floor</th><th>Limited</th></tr></thead><tbody id="detail"></tbody></table></section>
<footer><p><b>Floor</b> sets each negative sum to zero. <b>Limited</b> transfers a percentage loss when the model starts higher than the hindcast and predicts a decline. It also changes some positive sums.</p>
<p>Each source is scored separately. The default groups repeat measurements at the same location, depth and year-month. Individual readings can differ from a four-year monthly average. The sample is small and includes repeated floats.</p>
<p id="caveat"></p><p>Data from <a href="https://doi.org/10.17882/42182">Argo GDAC</a>,
<a href="https://doi.org/10.1594/PANGAEA.830245">Krahmann M90</a>,
<a href="https://doi.org/10.1594/PANGAEA.817220">Bange M91</a> and
<a href="https://doi.org/10.26008/1912/bco-dmo.503145.1">GP16 ODF</a>.</p></footer></main>
<script>
const data=__ROWS__, $=id=>document.getElementById(id),fmt=v=>(+v).toFixed(2);
const names={balanced:'Group repeats',profiles:'Each profile',tight:'Tighter locations',error_le1:'Reported error ≤ 1'};
const note={Argo1:'Only delayed-mode adjusted oxygen flagged good. The tighter check uses 0.25° and 5 m instead of 0.5° and 10 m.',
Argo2:'Sensitivity check only. Oxygen flagged probably good is excluded from the primary result.',
M90:'Near-zero sensor readings have calibration uncertainty. Treat values below 3 µmol/kg with caution.',
M91:'Winkler bottle measurements from December 2012. Few sites match the sample grid.',
GP16:'The 2013 transect sits between sampled latitudes. This separate sensitivity check interpolates model inputs and counts each cast separately.'};
function draw(){
 const s=$('source').value,rows=data.filter(r=>r.source==s&&r.frequency===$('freq').value);
 const prev=$('weight').value; $('weight').replaceChildren();
 const opts=[...new Set(rows.map(r=>r.weighting))].sort((a,b)=>Number(b==='balanced')-Number(a==='balanced'));
 for(const k of opts)$('weight').add(new Option(names[k]||k.replace('float_','Float '),k));
 $('weight').value=opts.includes(prev)?prev:'balanced';
 const pick=k=>rows.find(r=>r.weighting===$('weight').value&&r.panel===k);
 const all=pick('all'),neg=pick('negative_members'),avg=pick('affected');
 $('info').textContent=all.n+' matched comparisons from '+all.profiles+' profiles. '+
 (avg?'Cases with a negative sum come from '+avg.platforms+(s.startsWith('Argo')?(+avg.platforms===1?' float.':' floats.'):' cruise.'):
 'No negative model sums in this subset.');
 const max=Math.max(.01,...[neg,avg].filter(Boolean).flatMap(r=>[+r.unchanged_mae,+r.floor_mae,+r.limited_mae]));
 function chart(id,title,row){
  let h='<h2>'+title+'</h2>';
  if(!row){$(id).innerHTML=h+'No applicable cases.';return}
  h+='<p class="note">'+row.n+(id==='member'?' negative model results':' affected comparisons')+'</p>';
  for(const [k,c,name] of [['unchanged','#597487','Unchanged'],['floor','#ae5a22','Floor'],['limited','#0c7a71','Limited']]){
   const val=row[k+'_mae'];h+='<div class="bar">'+name+'<i style="background:'+c+';width:'+100*val/max+'%"></i><b>'+fmt(val)+'</b></div>';
  }
  $(id).innerHTML=h+'<p class="note">Closer to the measurement · Floor '+row.floor_closer+' · Limited '+row.limited_closer+'</p>';
 }
 chart('member','Individual negative results',neg);chart('ensemble','Five-model mean at those sites',avg);
 $('detail').innerHTML='';
 for(const [k,n] of [['all','All means'],['baseline_lt20','Baseline below 20'],['observed_lt1','Measured below 1'],['changed_nonnegative','Other changed members']]){
  const r=pick(k);if(r)$('detail').innerHTML+='<tr><td>'+n+'</td><td>'+r.n+'</td>'+['unchanged','floor','limited'].map(m=>'<td>'+fmt(r[m+'_mae'])+'</td>').join('')+'</tr>';
 }
 $('caveat').textContent=note[s];
}
document.querySelectorAll('select').forEach(s=>s.onchange=draw);draw();
</script></html>"""

if __name__ == "__main__":
    root = Path(sys.argv[1])
    with (root/"scores.csv").open() as f:
        rows = list(csv.DictReader(f))
    payload = json.dumps(rows, separators=(",", ":")).replace("<", r"\u003c")
    (root/"observations.html").write_text(PAGE.replace("__ROWS__", payload), encoding="utf-8")
