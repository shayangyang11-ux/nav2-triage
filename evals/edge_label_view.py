"""Standalone offline annotation sheet. Only reduced timing tracks reach the browser."""
# ruff: noqa: RUF001

import json

from evals.edge_library import fingerprint
from evals.retention_view import STYLE


def sheet(sample, previous):
    data = {
        "sample": fingerprint(sample),
        "previous": fingerprint(previous) if previous else None,
        "length": sample.length_ms,
        "odom": sample.odometry,
        "scans": [
            [t, int(bool(s and i and sample.frames[i - 1][1] == s)) if s else -1]
            for i, (t, s) in enumerate(sample.frames)
        ],
    }
    return PAGE.replace("__STYLE__", STYLE).replace(
        "__TIMES__", json.dumps(data, separators=(",", ":"))
    )


PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'">
<title>独立标注 · Nav2 Triage</title>
<style>__STYLE__
canvas{width:100%;height:168px;touch-action:none;cursor:crosshair;background:#f6f9fc}
input,select,button{font:inherit;max-width:100%;padding:8px 12px;border:1px solid #bcced9;border-radius:6px;background:white;color:inherit}
button{cursor:pointer;font-weight:600;color:#15557b}button:hover{border-color:#148875}
.primary{background:#096c63;color:white}label{display:grid;gap:5px;font-size:14px}
.flex{display:flex;align-items:end;gap:10px;flex-wrap:wrap;margin:12px 0}
input[type=number]{width:120px}#msg{color:#a24017}code{color:#416079}
</style><main><header><strong>NAV2 TRIAGE　 /　 EA-007</strong>
<h1>独立标注</h1><code id="key"></code></header>
<section><h3>录制时间线</h3>
<small id="stats"></small><p>上轨为扫描到达，橙色代表相邻帧时间戳重复，灰色代表未知。下轨为里程计。横轴为相对首条消息的毫秒数。</p>
<canvas id="plot" aria-label="扫描与里程计到达时间，可拖动选区"></canvas>
<div class="flex"><label>起点（含）<input type="number" id="start" min="0"></label>
<label>终点（不含）<input type="number" id="end" min="1"></label>
<button id="zoom">放大选区</button><button id="reset">全段</button></div>
<div class="flex"><select id="kind" aria-label="事件类型"><option value="arrival_gap">扫描断流</option>
<option value="header_repeated">时间戳冻结</option></select><button id="add">添加区间</button></div>
<small>拖选或直接填写毫秒数。请用独立记录核对起止时间。缺少依据时选择待核实。</small>
<div id="list"></div></section>
<section><h3>保存本次判读</h3>
<div class="flex"><label>整段结论<select id="verdict"><option value="">请选择</option>
<option value="events">有事件</option><option value="clean">确认正常</option><option value="uncertain">待核实</option></select></label>
<label>复核人代号<input id="reviewer" maxlength="96" placeholder="operator-01"></label>
<label>独立证据编号<input id="reference" maxlength="96" placeholder="log-001"></label>
<button class="primary" id="save">下载标注 JSON</button></div>
<small>下载后通过 edge_dataset review 导入。修订需重新标完整段，历史记录保留。</small>
<div id="msg" role="status" aria-live="polite"></div></section></main>
<script>
'use strict';
const data=__TIMES__, $=id=>document.getElementById(id), plot=$('plot');
let left=0,right=data.length,anchor=null;
const events=[], msg=text=>$('msg').textContent=text;
$('key').textContent='样本 '+data.sample.slice(0,16)+(data.previous?'  /  修订':'  /  首次判读');
$('stats').textContent=data.length+' ms   ·   '+data.scans.length+' 帧扫描   ·   '+data.odom.length+' 条里程计';
function range(){
  const a=$('start').valueAsNumber,b=$('end').valueAsNumber;
  return Number.isInteger(a)&&Number.isInteger(b)&&a>=0&&a<b&&b<=data.length?[a,b]:null;
}
function draw(){
  const w=plot.clientWidth,h=168,ratio=window.devicePixelRatio||1;
  plot.width=w*ratio;plot.height=h*ratio;
  const ctx=plot.getContext('2d'),x=t=>(t-left)/(right-left)*(w-24)+12;
  ctx.scale(ratio,ratio);ctx.font='12px system-ui';
  for(const e of events){ctx.fillStyle='#d4f2eb';ctx.fillRect(x(e.start_ms),6,x(e.end_ms)-x(e.start_ms),130)}
  const sel=range();
  if(sel){ctx.fillStyle='#2563eb24';ctx.fillRect(x(sel[0]),6,x(sel[1])-x(sel[0]),130)}
  for(const [t,s] of data.scans)if(t>=left&&t<right){
    ctx.fillStyle=s===1?'#c35d16':s===0?'#0b8474':'#8796a7';ctx.fillRect(x(t),20,2,43)
  }
  ctx.fillStyle='#315d97';for(const t of data.odom)if(t>=left&&t<right)ctx.fillRect(x(t),91,2,32);
  const n=Math.max(1,Math.min(8,Math.floor(w/85),right-left));
  for(let i=0;i<=n;i++){
    ctx.textAlign=i===0?'left':i===n?'right':'center';
    const t=Math.round(left+(right-left)*i/n);ctx.fillText(t,x(t),154)
  }
}
function point(e){return Math.round(left+(right-left)*Math.min(1,Math.max(0,(e.clientX-plot.getBoundingClientRect().left-12)/(plot.clientWidth-24))))}
plot.onpointerdown=e=>{anchor=point(e);plot.setPointerCapture(e.pointerId)};
plot.onpointermove=e=>{if(anchor===null)return;const p=point(e);
  $('start').value=Math.min(anchor,p);$('end').value=Math.max(anchor,p);draw()};
plot.onpointerup=plot.onpointercancel=()=>{anchor=null};
$('zoom').onclick=()=>{if(!range())return msg('请先选择有效区间');[left,right]=range();draw()};
$('reset').onclick=()=>{left=0;right=data.length;draw()};
$('start').oninput=$('end').oninput=draw;
function refresh(){
  $('list').replaceChildren();msg('');draw();
  events.forEach((e,i)=>{
    const line=document.createElement('div'),button=document.createElement('button');
    line.className='line';line.textContent=(e.kind==='arrival_gap'?'扫描断流':'时间戳冻结')+'   ['+e.start_ms+', '+e.end_ms+') ms';
    button.textContent='移除';button.onclick=()=>{events.splice(i,1);if(!events.length)$('verdict').value='';refresh()};
    line.append(button);$('list').append(line)
  })
}
$('add').onclick=()=>{
  if(!range()||events.length>=128)return msg('区间无效或超过 128 个事件');
  const [start_ms,end_ms]=range();
  if(events.some(e=>start_ms<e.end_ms&&end_ms>e.start_ms))return msg('区间重叠，请重新选择');
  events.push({kind:$('kind').value,start_ms,end_ms});events.sort((a,b)=>a.start_ms-b.start_ms);
  $('verdict').value='events';$('start').value=$('end').value='';refresh()
};
$('save').onclick=()=>{
  const reviewer=$('reviewer').value.trim(),reference=$('reference').value.trim(),verdict=$('verdict').value;
  if(!verdict||(verdict==='events')!==Boolean(events.length))return msg('请确认整段结论与区间一致');
  if(![reviewer,reference].every(s=>/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$/.test(s)))return msg('请填写英文或数字开头的代号和证据编号，可使用 . _ -');
  const payload={schema_version:'edge-review/v1',sample:data.sample,previous:data.previous,reviewer,reference,verdict,events};
  const link=document.createElement('a');link.download='review-'+data.sample.slice(0,16)+'.json';
  link.href=URL.createObjectURL(new Blob([JSON.stringify(payload,null,2)],{type:'application/json'}));
  link.click();setTimeout(()=>URL.revokeObjectURL(link.href),5000);msg('已请求下载，请将 JSON 导入对应的本地库。')
};
window.addEventListener('resize',draw);draw();
</script></html>"""
