"""Make an offline scorecard for the held-out hindcast test."""
import csv
import json
from pathlib import Path
import sys

from validate_history import SLICES, SPLITS

# Keep the original two-treatment report reproducible on both archive versions.
METHODS = ("unchanged", "floor", "limited")


def compact(root):
    def read(name):
        with (root / (name+".csv")).open() as f:
            return list(csv.DictReader(f))

    metrics, diagnostics = read("ensemble"), read("diagnostics")
    members = read("members")
    scores = {}
    for split in SPLITS:
        for token in SLICES:
            def take(r):
                return r["split"] == split and r["period"] == token

            negatives = [r for r in filter(take, members) if r["panel"] == "raw_negative"]
            count = sum(int(r["n"]) for r in negatives)
            member_mae = [sum(float(r[m+"_ae_sum"]) for r in negatives)/count
                          for m in METHODS] if count else []
            tables = {}
            for row in filter(take, metrics):
                panel = row["panel"]
                if panel.startswith("lat_"):
                    continue
                tables.setdefault(panel, {})[row["method"]] = [
                    int(row["n"]), *[round(float(row[k]), 5) if row[k] else None
                                     for k in ("mae", "bias", "rmse", "mean_sd")]]
            details = {r["method"]: r for r in filter(take, diagnostics) if r["method"] in METHODS}
            if set(details) != set(METHODS):
                raise ValueError("Incomplete diagnostics")
            scores[split+"_"+token] = dict(tables=tables, details=details,
                                                    count=count, member_mae=member_mae)
    return scores


HTML = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Oxygen · Historical validation</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f5f8f7;color:#123246;font:16px/1.45 system-ui,sans-serif}
main{max-width:980px;margin:32px auto;padding:0 18px}h1{font-size:clamp(26px,4vw,40px);line-height:1.16;margin:8px 0}
small,label{font-weight:700;color:#11635c}small{letter-spacing:.12em}nav{display:flex;gap:16px;margin:20px 0;flex-wrap:wrap}
label{flex:1 1 190px}select{display:block;font:inherit;background:white;color:#123246;border-radius:6px;
border:1px solid #9bb6be;padding:9px;margin-top:5px;width:100%}section{background:white;padding:20px;margin:16px 0;
border:1px solid #d5e3e1;border-radius:12px}h2{font-size:21px;margin:0 0 6px}p{margin:6px 0 12px}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}td,th{border-bottom:1px solid #dee8eb;
text-align:right;padding:10px 5px}th:first-child,td:first-child{text-align:left}th{font-size:14px}
.bar{width:35%}i{display:block;border-radius:3px;height:16px;background:var(--color)}
#lead{background:#e3f3ec;border-radius:6px;padding:12px 14px;margin:14px 0 0}
footer,.sub{font-size:14px;color:#425e6d}strong{font-weight:700}#explain{font-size:15px}
@media(max-width:640px){main{padding:0 10px;margin:16px auto}section{padding:12px}td,th{font-size:12px;padding:7px 3px}
.bar{display:none}table{table-layout:fixed}th:first-child{width:28%}nav{gap:7px}label{flex-basis:100%}td{overflow-wrap:anywhere}}
</style>
<main><small>EASTERN PACIFIC · FIVE MODELS</small>
<h1>Which method comes closest to the hindcast?</h1>
<p>Compare changes estimated from five historical simulations with a later period of the oxygen hindcast
that was held out of the baseline. A third estimate keeps the baseline unchanged.</p>
<nav>
<label>Baseline → test period<select id="split"><option value="primary">2006–09 → 2011–14</option>
<option value="early">2006–08 → 2009–11</option><option value="late">2009–11 → 2012–14</option></select></label>
<label>Time of year<select id="time"><option value="annual">Annual</option><option value="DJF">Dec–Feb</option>
<option value="MAM">Mar–May</option><option value="JJA">Jun–Aug</option><option value="SON">Sep–Nov</option></select></label>
<label>Sample for error chart<select id="panel"></select></label></nav>
<section aria-live="polite"><h2>Average absolute error · mmol/m³</h2>
<p id="count"></p><p class="sub">Shorter bars indicate smaller errors. Bias above zero means the estimate is too high.</p>
<table><thead><tr><th>Method</th><th class="bar"></th><th>Error</th><th>Bias</th><th>RMSE</th><th>SD</th></tr></thead>
<tbody id="scores"></tbody></table><p id="lead"></p>
<p class="sub">RMSE gives large errors more weight. SD is the average spread across models. A narrow spread can still accompany a large error.</p></section>
<section><h2>Where the raw sum went negative</h2>
<p id="explanation"></p>
<table><thead><tr><th>Absolute error</th><th>Unchanged</th><th>Floor</th><th>Limited</th></tr></thead>
<tbody id="affected"></tbody></table>
<p class="sub">Errors from different models can offset each other in an average. The two rows answer different questions.</p></section>
<section><h2>Low oxygen across the full sample</h2><p id="full"></p>
<table><thead><tr><th>Below<br>mmol/m³</th><th>Hindcast</th><th>Unchanged</th><th>Floor</th><th>Limited</th></tr></thead>
<tbody id="low"></tbody></table>
<p class="sub">Counts refer to sampled locations and depths. The cutoffs are diagnostics and do not define species tolerances or ocean area.</p></section>
<div id="explain"><p><strong>Floor at zero</strong> keeps the model’s absolute change and replaces negative sums with flagged zeroes.</p>
<p><strong>Limited decline</strong> transfers the percentage loss when a model starts above the hindcast and predicts a decline. It can change positive sums too.</p></div>
<footer>All comparisons require the same five models. Each location and depth has equal weight.
This short historical test uses the same hindcast product for both periods. Future performance and agreement with independent observations remain open questions.</footer></main>
<script>
const all=__SCORES__, $=id=>document.getElementById(id);
const methods=['unchanged','floor','limited'], labels=['Unchanged','Floor at zero','Limited decline'];
const names={all:'All samples',any_negative:'Any negative sum',changed_positive_only:'Positive sums changed only',
baseline_lt20:'Baseline below 20',baseline_20_50:'Baseline 20 to <50',baseline_ge50:'Baseline 50 or above'};
const colors=['#567182','#ae621c','#08766d'], fmt=x=>x===null?'—':x.toFixed(3);
for(let i=1;i<=12;i++)$('time').add(new Option(new Date(2000,i-1,1).toLocaleString('en',{month:'long'}),'month_'+String(i).padStart(2,'0')));
function draw(){
 const {tables,details:d,count,member_mae}=all[$('split').value+'_'+$('time').value];
 const last=$('panel').value; $('panel').replaceChildren();
 for(const p of Object.keys(tables))$('panel').add(new Option(names[p]||parseFloat(p).toFixed(1)+' m',p));
 $('panel').value=tables[last]?last:'all';
 const sel=tables[$('panel').value],max=Math.max(.00001,...methods.map(k=>sel[k][1]));
 $('count').textContent=sel.floor[0].toLocaleString('en')+' matched location–depth pairs. Concentrations are averaged across models before scoring.';
 $('scores').innerHTML=methods.map((k,i)=>'<tr><td>'+labels[i]+'</td><td class="bar"><i style="--color:'+colors[i]+
 ';width:'+100*sel[k][1]/max+'%"></i></td>'+sel[k].slice(1).map(x=>'<td>'+fmt(x)+'</td>').join('')+'</tr>').join('');
 const diff=sel.floor[1]-sel.limited[1];
 $('lead').textContent=Math.abs(diff)<.0005?'The two treatments have almost identical average absolute error.':
 (diff>0?'Limited decline':'Floor at zero')+' has '+fmt(Math.abs(diff))+' mmol/m³ less average absolute error than the other correction.';
 if(sel.unchanged[1]<Math.min(sel.floor[1],sel.limited[1]))
   $('lead').textContent+=' The unchanged baseline has the smallest error here.';
 const neg=tables.any_negative;
 $('explanation').textContent=count?count+' individual model results went negative across '+neg.floor[0]+
 ' location–depth pairs. The first row scores only those individual results. The second scores all five models averaged at those locations.':'No negative sums in this period.';
 const line=(name,values)=>'<tr><td>'+name+'</td>'+values.map(x=>'<td>'+fmt(x)+'</td>').join('')+'</tr>';
 $('affected').innerHTML=count?line('Individual',member_mae)+line('Five-model mean',methods.map(k=>neg[k][1])):'';
 $('full').textContent='All '+Number(d.floor.n).toLocaleString('en')+' pairs for this period and time of year, across all depths.';
 $('low').innerHTML=[5,20,50].map(t=>'<tr><td>'+t+'</td><td>'+d.floor['target_lt'+t]+'</td>'+
 methods.map(k=>'<td>'+d[k]['estimated_lt'+t]+'</td>').join('')+'</tr>').join('');
}
document.querySelectorAll('select').forEach(s=>s.onchange=draw);draw();
</script></html>"""

if __name__ == "__main__":
    folder = Path(sys.argv[1])
    payload = json.dumps(compact(folder), separators=(",", ":"), allow_nan=False)
    (folder/"validation.html").write_text(HTML.replace("__SCORES__", payload), encoding="utf-8")
