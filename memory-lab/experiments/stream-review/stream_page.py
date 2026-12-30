"""Build an offline viewer. Timing comes from recorded AppKit acknowledgements."""
import json,statistics,math
from scope_run import rows,G,ident,load
ROOT=G.parent
def collect():
    data=[]
    for tag in ('locked','fresh','blind','new','novel','holdout'):
        label='demand-'+tag
        for r,x in zip(rows(G/'out'/(label+'.jsonl')),load(tag),strict=True):
            assert ident(r)==ident(x)
            t=r['stream']
            data.append(dict(i=len(data)+1,tag=tag,slot=ident(r),q=x['text'],a=r['response'],
                route=r['route'],count=len(r['events'])+len(r['attempts']),first=t['first_ms'],end=t['complete_ms'],
                delta=t['first_delta_ms'],model=t['model_done_ms'],start=r['events'][-1]['t'],
                frames=r['frames']))
    assert len(data)==768
    return data

PAGE="""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>云熙 · 逐轮流式回放</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#183c37;background:#f5f6f1;font:15px/1.65 system-ui,'PingFang SC',sans-serif;font-variant-numeric:tabular-nums}
main{max-width:985px;margin:4vh auto;padding:0 22px}header,.flex,.inputs,.stats{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header{justify-content:space-between;margin-bottom:18px}h1{margin:0;font-size:clamp(23px,3.6vw,34px);letter-spacing:-.03em}
small,.sub{font-size:13px;color:#536e67}strong{display:block;font-size:24px;line-height:1.45}
.stats{display:grid;grid-template-columns:repeat(4,1fr);padding:18px 0;margin-bottom:10px;border-block:1px solid #d1ddd4}
.inputs{margin:20px 0;gap:8px}button,select,input{font:inherit;color:inherit;background:white;padding:7px 12px;border:1px solid #cad7cd;border-radius:9px;min-width:0}
button,select{cursor:pointer}button:hover{border-color:#1d7061}button:disabled{opacity:.4;cursor:auto}
input[type=search]{flex:1;min-width:130px}#play{background:#136c59;color:white;font-weight:550}#pick{width:100%;margin-top:2px}
section{background:white;padding:clamp(16px,3.5vw,32px);border-radius:18px;border:1px solid #d9e0d9}
#msg,#reply{max-width:86%;padding:12px 17px;border-radius:15px;white-space:pre-wrap;overflow-wrap:anywhere;margin:18px 0 12px;font-size:16px;width:fit-content}
#msg{margin-left:auto;background:#e7f2ed;border-bottom-right-radius:3px}#reply{background:#f3f4ef;border-bottom-left-radius:3px;min-height:49px;margin-top:6px}
#reply.busy:after{content:"";display:inline-block;width:2px;height:1em;background:#18846c;vertical-align:-2px;margin-left:2px}
.between{justify-content:space-between}.bar{height:13px;display:flex;border-radius:5px;overflow:hidden;margin:20px 0 6px}
#pre{background:#dee6e2}#wait{background:#e1ab60}#write{background:#22816d}
input[type=range]{margin:0;padding:0;width:100%;accent-color:#155c50}#timing{margin-bottom:17px}
footer{max-width:80ch;font-size:13px;color:#526b64;margin:18px 0}
@media(max-width:620px){.stats{grid-template-columns:repeat(2,1fr)}main{padding:0 12px}#msg,#reply{max-width:96%}button,select{padding:6px 9px}}
</style><main><header><h1>云熙 · 流式回复实测</h1><small>GPT-6.2 Sol　/　低推理　/　离线回放</small></header>
<div class="stats"><div>当前筛选<strong id="n"></strong></div><div>平均首字<strong id="avg"></strong></div><div>平均完整回复<strong id="full"></strong></div><div>95% 看到首字用时不超过<strong id="tail"></strong></div></div>
<div class="inputs"><input type="search" id="find" aria-label="搜索对话" placeholder="搜索问题或回复"><select id="filter" aria-label="筛选"><option value="all">所有对话</option><option value="one">无需复核</option><option value="review">先复核记忆</option><option value="slow">首字超过 3 秒</option><option value="late">模型结束后才显示</option></select>
<select id="sort" aria-label="排序"><option value="i">按原顺序</option><option value="first">首字最慢优先</option><option value="end">完整最慢优先</option><option value="gap">提前最多优先</option></select>
<select id="pick" aria-label="选择对话"></select></div>
<section id="pane"><div class="flex between sub"><span id="id"></span><span id="mode"></span></div>
<div id="msg"></div><small>云熙</small><div id="reply"></div>
<div class="bar" aria-hidden="true"><div id="pre"></div><div id="wait"></div><div id="write"></div></div>
<input id="clock" type="range" min="0" step="1" aria-label="回放时间">
<div id="timing" class="flex between sub"><span id="now"></span><span id="stamp"></span></div>
<div class="flex between"><div class="flex"><button id="play">重播</button><select id="speed" aria-label="回放速度"><option value="1">原速</option><option value=".5">半速</option><option value="2">两倍速</option></select></div><div class="flex"><button id="back">上一轮</button><button id="next">下一轮</button></div></div></section>
<footer>灰色是检索及必要的记忆复核，橙色是向模型请求回复后等到首字绘制，绿色是首字到完成。首字和完成取自 Mac 测试窗口的绘制回执，中间按正文分片提交时间近似回放。浏览器的回放速度不参与实测。仅包含模拟对话，打开此页不会发送请求。</footer></main>
<script id="data" type="application/json">DATA_HERE</script><script>
const $=s=>document.getElementById(s), all=JSON.parse($('data').textContent);
const sec=x=>(x/1000).toFixed(2)+' 秒';
let list=[],k=0,r,t=0,raf=0,chars=[];
function stop(){cancelAnimationFrame(raf);raf=0;$('play').textContent=r&&t>0&&t<r.end?'继续':'重播'}
function paint(point){
 t=Math.min(r.end,Math.max(0,point));$('clock').value=t;
 let n=0;if(t>=r.first)for(const f of r.frames){if(f[0]>t)break;n=f[1]}
 $('reply').textContent=n?chars.slice(0,n).join(''):'等待正文…';
 $('reply').className=t<r.end?'busy':'';
 $('now').textContent=sec(t)+' / '+sec(r.end)
}
function select(i){
 stop();k=i;r=list[k];if(!r)return;
 chars=Array.from(r.a);$('pick').selectedIndex=k;$('clock').max=Math.ceil(r.end);
 $('id').textContent='#'+r.i+'　'+r.tag+' / '+r.slot;
 $('mode').textContent=(r.route==='review'?'先复核记忆':r.route==='direct'?'直接带入记忆':'直接回复')+' · '+r.count+' 次请求';
 $('msg').textContent=r.q;$('stamp').textContent='首字 '+sec(r.first)+'　完整 '+sec(r.end)+'　提前 '+sec(r.end-r.first);
 $('back').disabled=k===0;$('next').disabled=k===list.length-1;
 for(let [name,v] of [['pre',r.start],['wait',r.first-r.start],['write',r.end-r.first]])$(name).style.width=v/r.end*100+'%';
 paint(r.end);stop()
}
function load(){
 stop();let word=$('find').value.trim().toLowerCase(),filter=$('filter').value,sort=$('sort').value;
 list=all.filter(d=>(d.q+' '+d.a).toLowerCase().includes(word)&&({all:true,review:d.route==='review',one:d.route!=='review',slow:d.first>3000,late:d.first>=d.model})[filter]);
 if(sort!=='i')list.sort((a,b)=>sort==='gap'?(b.end-b.first)-(a.end-a.first):b[sort]-a[sort]);
 $('pane').hidden=!list.length;$('pick').replaceChildren(...list.map(d=>new Option('#'+d.i+'　'+sec(d.first)+'　'+d.q.slice(0,50),d.i)));
 $('pick').disabled=!list.length;$('n').textContent=list.length+' 轮';
 let mean=f=>list.length?sec(list.reduce((s,d)=>s+d[f],0)/list.length):'—';
 $('avg').textContent=mean('first');$('full').textContent=mean('end');
 $('tail').textContent=list.length?sec(list.map(d=>d.first).sort((a,b)=>a-b)[Math.ceil(list.length*.95)-1]):'—';select(0)
}
$('play').onclick=()=>{
 if(raf){stop();return}if(t>=r.end)paint(0);
 let stamp=performance.now();$('play').textContent='暂停';
 function tick(at){paint(t+Math.max(0,at-stamp)*Number($('speed').value));stamp=at;if(t<r.end)raf=requestAnimationFrame(tick);else stop()}
 raf=requestAnimationFrame(tick)
};
$('find').oninput=$('filter').onchange=$('sort').onchange=load;
$('clock').oninput=e=>{paint(Number(e.target.value));stop()};
$('pick').onchange=e=>select(e.target.selectedIndex);$('back').onclick=()=>select(k-1);$('next').onclick=()=>select(k+1);
load();
</script></html>"""
if __name__=='__main__':
    encoded=json.dumps(collect(),ensure_ascii=False,separators=(',',':')).replace('<',r'\u003c')
    (ROOT/'逐轮流式回放.html').write_text(PAGE.replace('DATA_HERE',encoded))
