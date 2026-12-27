<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>卫戍协议 · 奇迹叠层对照</title>
<style>
:root{color-scheme:light dark;--bg:light-dark(#f6f7f8,#14191f);--ink:light-dark(#1a2730,#eaf1f7);--dim:light-dark(#536571,#a6b9c6);--line:light-dark(#d7e0e5,#33404b);--paper:light-dark(white,#1d252d);--a:light-dark(#006961,#59dac1);--b:light-dark(#8e4800,#f1ba68);--c:light-dark(#4257bb,#afbeff)}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.6 system-ui,"Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1120px;margin:auto;padding:28px 20px}h1,h2,p{margin:0}h1{font-size:26px}h2{font-size:17px;font-weight:600}p,small,label{color:var(--dim)}.pick,.stats,.legend{display:flex;gap:16px;flex-wrap:wrap;margin:15px 0}
label,.stat{flex:1;min-width:min(205px,100%)}select{display:block;width:100%;padding:9px;border:1px solid var(--line);border-radius:6px;color:var(--ink);background:var(--paper);font:inherit;margin-top:4px;min-height:44px}
section,.stat{background:var(--paper);border-radius:10px;padding:16px 19px}section{margin:16px 0}strong{display:block;color:var(--a);font-size:22px;margin:4px 0}small{font-size:13px}#note{overflow-wrap:anywhere}
.legend{align-items:center;gap:6px 22px;font-size:13px}.legend span{display:inline-flex;align-items:center;gap:7px}.legend i{display:inline-block;width:24px;border-top:3px solid var(--a)}.legend .dashed{border-top:2px dashed var(--b)}.legend .dot{border-top:3px dotted var(--c)}.legend .shade{border:0;background:var(--a);opacity:.2;height:10px}
svg{width:100%;display:block;overflow:visible}svg text{fill:var(--dim);font-size:12px}.wrap{overflow-x:auto;margin-top:12px}table{border-collapse:collapse;width:100%;white-space:nowrap;text-align:right}th,td{padding:8px 10px;border-bottom:1px solid var(--line)}th{font-weight:500;color:var(--dim)}th:first-child,td:first-child{text-align:left}td:nth-child(4){font-weight:600;color:var(--a)}tbody tr:hover{background:color-mix(in srgb,var(--a) 6%,transparent)}tbody tr.focus{background:color-mix(in srgb,var(--c) 7%,transparent)}
@media(max-width:590px){main{padding:16px 10px}section,.stat{padding:12px}.stats,.pick{gap:9px}h1{font-size:22px}.stat strong{display:inline;margin-left:10px;font-size:19px}.stat small{display:block}select{font-size:16px}}
</style>
</head>
<body>
<main>
<h1>卫戍协议 · 奇迹叠层对照</h1>
<p>以这局联机终极的资金和升级节奏重抽商店。各轮假设存活，概率仅指叠层达标。</p>
<div class="pick">
<label>场景<select id="scene"></select></label>
<label>场景内的来牌分组<select id="group"></select></label>
<label>对照场景 · 全部样本<select id="compare"></select></label>
</div>
<div aria-live="polite">
<p id="note"></p>
<div id="stats" class="stats"></div>
</div>
<section>
<h2>每回合作战末奇迹层数</h2>
<div class="legend"><span><i></i>所选组均值</span><span><i class="shade"></i>所选组 P25–P75</span><span><i class="dashed"></i><b id="ref"></b></span><span><i class="dot"></i>本局实战</span></div>
<svg id="plot" height="290" role="img" aria-label="第1到15回合的奇迹层数趋势，数值见下表"></svg>
<p id="timing"></p>
</section>
<section>
<h2>目标、实战与期望</h2>
<p>每格目标来自一局实战。概率为累计到该轮作战末的比例。两项兼达要求奇迹 ≥328 且投资人 ≥100。</p>
<div class="wrap">
<table>
<thead><tr><th>回合</th><th>奇迹目标</th><th>实战</th><th>奇迹均值</th><th>对照均值</th><th>投资人目标</th><th>实战</th><th>投资人均值</th><th>等级目标</th><th>≥100</th><th>≥200</th><th>≥328</th><th>两项兼达</th></tr></thead>
<tbody id="rounds"></tbody></table>
</div>
</section>
<p>发到指商店展示，拿到包括购买和免费招募。分组反映同一批模拟中的相关性。灰标会改变卡池，两名或三名不同助力上阵分别提供每轮 2 层或 4 层。对照关被动场景时只移除这部分收益。</p>
</main>
<script type="application/json" id="data">__MIRACLE_DATA__</script>
<script>
"use strict";
const el=id=>document.getElementById(id);
const {results,observed}=JSON.parse(el("data").textContent);
const scene=el("scene"), compare=el("compare"), group=el("group");
const pct=x=>(x>0&&x<.0001?"<0.01":(x*100).toFixed(2))+"%";
const band=v=>v[0]===v[1]?v[0]:v.join("–");
function options(select,names,preferred){
  select.replaceChildren(...names.map(n=>new Option(n,n)));
  select.value=names.includes(preferred)?preferred:names[0];
}
function chart(a,b){
  const host=el("plot"), w=Math.max(230,host.clientWidth), h=290;
  const top=Math.max(400,Math.ceil(Math.max(...a.map(r=>r.p75),...b.map(r=>r.mean))/50)*50);
  const x=i=>36+(w-50)*i/14, y=v=>h-34-(h-52)*v/top;
  let s="";
  for(const v of [0,100,200,328,top]){
    s+='<path d="M34 '+y(v)+'H'+(w-12)+'" stroke="var(--line)" stroke-dasharray="'+(v===328?'4 3':'none')+'"/><text x="28" y="'+(y(v)+4)+'" text-anchor="end">'+v+'</text>';
  }
  for(let i=0;i<15;i++){
    if(w<420 && i%2)continue;
    s+='<text x="'+x(i)+'" y="'+(h-9)+'" text-anchor="middle">'+(i+1)+'</text>';
  }
  const coords=vs=>vs.map((v,i)=>x(i)+","+y(v));
  function line(vs,color,dash){
    return '<polyline fill="none" stroke="'+color+'" stroke-width="2.5" stroke-dasharray="'+dash+'" points="'+coords(vs).join(" ")+'"/>';
  }
  const shade=coords(a.map(r=>r.p75)).concat(coords(a.map(r=>r.p25)).reverse());
  s+='<polygon fill="var(--a)" fill-opacity=".14" points="'+shade.join(" ")+'"/>';
  s+=line(b.map(r=>r.mean),"var(--b)","7 5");
  s+=line(observed.rounds.map(r=>r[1]),"var(--c)","2 4");
  s+=line(a.map(r=>r.mean),"var(--a)","none");
  host.innerHTML=s;
}
function selection(){
  const base=results[scene.value];
  return group.value==="全部"?base:base.groups[group.value];
}
function render(){
  const chosen=selection(), a=chosen.rounds, b=results[compare.value].rounds;
  const config=results[scene.value].config;
  el("note").textContent="样本 "+chosen.n.toLocaleString("zh-CN")+" 局"+(chosen.n<100?"（样本少，谨慎解读）":"")+" · 灰标 "+((config.bans||[]).join("、")||"无");
  el("stats").innerHTML=[100,200,328].map((t,i)=>{
    const r=[11,13,14][i], k=chosen.first[t];
    return '<div class="stat">R'+r+' 末奇迹 ≥'+t+'<strong>'+pct(a[r-1]["p"+t])+'</strong><small>首达中位 '+(k.median?"R"+k.median:"未过半")+' · R15 末 '+pct(k.reached/chosen.n)+'</small></div>';
  }).join("");
  el("ref").textContent=compare.value+"均值";
  chart(a,b);
  const entry=chosen.first[328].openingByRound.reduce((v,k)=>v+k,0)/chosen.n;
  el("timing").textContent="本局在 R11 入店达 100、R13 休整结束过 200、R14 作战中过 328。所选组到 R15 入店时已有 328 层的比例为 "+pct(entry)+"。";
  el("rounds").innerHTML=a.map((v,i)=>{
    const [r,m,j,,mb,ib,lb]=observed.rounds[i];
    const values=[r,band(mb),m,v.mean.toFixed(1),b[i].mean.toFixed(1),band(ib),j,v.investor.toFixed(1),band(lb),pct(v.p100),pct(v.p200),pct(v.p328),pct(v.both)];
    return '<tr class="'+([11,13,14].includes(r)?"focus":"")+'">'+values.map(x=>"<td>"+x+"</td>").join("")+"</tr>";
  }).join("");
}
function resetGroups(){
  options(group,["全部",...Object.keys(results[scene.value].groups).sort()],group.value);
  render();
}
const names=Object.keys(results);
options(scene,names,names[0]);
options(compare,names,names[1]);
scene.onchange=resetGroups;
compare.onchange=group.onchange=render;
resetGroups();
new ResizeObserver(()=>chart(selection().rounds,results[compare.value].rounds)).observe(el("plot"));
</script>
</body></html>
