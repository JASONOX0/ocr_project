'use strict';
(()=>{
const $=id=>document.getElementById(id),NS='http://www.w3.org/2000/svg';
const embedded=JSON.parse($('embedded-color-data')?.textContent||'null'),offline=!!embedded;
let colorMode=offline||new URLSearchParams(location.search).get('mode')==='colors',colorRegion=null,colorPinned=false;
let project=new URLSearchParams(location.search).get('project')||'1',token,doc,data,byRegion=new Map(),selected=null,preview=null,picking=false,view,fitWidth,drag=null,detailAbort,imageTimer,detailURL,baseURL,renderNumber=0,saving=false;
const svg=$('map'),viewport=$('viewport');
const api=(path,q={})=>path+'?'+new URLSearchParams({project,...q});
const row=()=>data?.state.matches.find(r=>r.label_id===selected);
const text=(id,value)=>$(id).textContent=value;
function el(tag,attrs={},value){const n=document.createElement(tag);for(const[k,v]of Object.entries(attrs))n.setAttribute(k,v);if(value!==undefined)n.textContent=value;return n}
function se(tag,attrs={}){const n=document.createElementNS(NS,tag);for(const[k,v]of Object.entries(attrs))n.setAttribute(k,v);return n}
function toast(message,error=false){text('toast',message);$('toast').classList.toggle('error',error);$('toast').hidden=false;clearTimeout(toast.timer);toast.timer=setTimeout(()=>$('toast').hidden=true,error?12000:5000)}
const method=r=>({direct:'所在色块',leader:'引导线',manual:'人工点选',unmatched:'未匹配'}[r.method]||r.method);
const status=r=>r.stale?'输入已变化':({auto:'自动建议',needs_review:'有疑点，建议检查',confirmed:'人工已确认',ignored:'无需关联'}[r.status]||r.status);
function filtered(){const q=$('search').value.trim().toLowerCase(),f=$('filter').value;return (data?.state.matches||[]).filter(r=>{
 const ok=f==='all'||f==='review'&&(r.status==='needs_review'||r.stale)||f==='auto'&&r.status==='auto'&&!r.stale||f==='confirmed'&&r.status==='confirmed'&&!r.stale||f==='ignored'&&r.status==='ignored'||f==='leader'&&r.method==='leader'||f==='direct'&&r.method==='direct'||f==='stale'&&r.stale;
 return ok&&(!q||[r.label_id,r.text,r.region_id].join(' ').toLowerCase().includes(q));
 }).sort((a,b)=>Number(b.stale)-Number(a.stale)||Number(b.status==='needs_review')-Number(a.status==='needs_review')||a.bbox[1]-b.bbox[1]||a.bbox[0]-b.bbox[0])}
function list(){const items=filtered();text('list-count',items.length+' 项');$('labels').replaceChildren();for(const r of items){const n=el('div',{class:'item '+r.status+(r.stale?' stale':'')+(selected===r.label_id?' selected':''),'data-label':r.label_id,tabindex:0});
 const head=el('div',{class:'item-head'});head.append(el('span',{},r.label_id.startsWith('M-')?'人工补框 '+r.label_id.slice(2,10):r.label_id),el('span',{},method(r)));n.append(head,el('div',{class:'item-text'},r.text||'未录入文字'),el('div',{class:'item-status'},status(r)));n.onclick=()=>chooseLabel(r.label_id,true);n.onkeydown=e=>{if(e.key==='Enter')chooseLabel(r.label_id,true)};$('labels').append(n)}
 if(!items.length)$('labels').append(el('p',{class:'muted',style:'padding:14px'},'此筛选没有结果。可以切换到“全部对应关系”。'));
}
function stats(){if(!data)return;const rows=data.state.matches;text('region-count',data.regions.length);text('total',rows.length);text('unresolved-count',rows.filter(r=>!r.region_id&&r.status!=='ignored').length);text('auto',rows.filter(r=>r.status==='auto'&&!r.stale).length);text('review',rows.filter(r=>r.status==='needs_review'||r.stale).length);text('confirmed',rows.filter(r=>r.status==='confirmed'&&!r.stale).length);text('ignored',rows.filter(r=>r.status==='ignored').length);$('stale-summary').hidden=!data.stale_count;text('stale',data.stale_count);text('saved',(offline?'离线快照 · 关联版本 ':'已保存 · 关联版本 ')+data.state.revision)}
function actual(){return preview||row()?.region_id}
function currentCandidate(){const r=row();if(!r)return null;return r.candidates.find(c=>c.region_id===actual())||null}
function leaderPoints(){const r=row();if(!r)return[];if(!preview||preview===r.region_id)return r.leader_points||[];return currentCandidate()?.leader_points||[]}
function addOriginalGlyphs(r,group){
 if(r.label_paths?.length){for(const path of r.label_paths)group.append(se('path',{d:path.d,fill:path.fill,'fill-rule':path.fill_rule,'data-source-path':path.source_path_index}));return}
 const b=r.bbox,t=se('text',{x:b[0],y:b[3]-(b[3]-b[1])*.18,fill:'#172820',style:`font:${(b[3]-b[1])*.9}px "Times New Roman",serif`});t.textContent=r.text;group.append(t);
}
function drawLeader(points,candidate=false,index=null){
 if(!points?.length)return;const d='M'+points.map(p=>p.join(',')).join('L'),scale=svg.getScreenCTM()?.a||1;
 $('leader-overlay').append(se('path',{d,class:'leader-halo'}),se('path',{d,class:'leader-stroke'+(candidate?' candidate-line':'')}));
 $('leader-overlay').append(se('circle',{cx:points.at(-1)[0],cy:points.at(-1)[1],r:3/scale}));
 if(index!==null){const t=se('text',{x:points.at(-1)[0]+6/scale,y:points.at(-1)[1]-5/scale,style:`font-size:${13/scale}px;stroke-width:${3/scale}px`});t.textContent=String(index);$('leader-overlay').append(t)}
}
function paint(){
 if(!data)return;svg.classList.toggle('inspect-mode',!colorMode);if(colorMode){paintColors();return}
 const r=row(),id=actual(),region=byRegion.get(id),scale=svg.getScreenCTM()?.a||1;
 for(const id of ['candidate-regions','active-region','leader-overlay','glyph-overlay','label-overlay'])$(id).replaceChildren();
 if(region)$('active-region').append(se('path',{d:region.path,fill:region.color,'fill-rule':'evenodd'}));
 if(r&&!region&&!preview&&r.leader_alternatives?.length){
  const seen=new Set();r.leader_alternatives.slice(0,4).forEach((c,i)=>{const rr=byRegion.get(c.region_id);if(rr&&!seen.has(rr.id)){$('candidate-regions').append(se('path',{d:rr.path,fill:rr.color,'fill-rule':'evenodd'}));seen.add(rr.id)}drawLeader(c.leader_points,true,i+1)});
 }else drawLeader(leaderPoints(),r?.status==='needs_review');
 if(r)addOriginalGlyphs(r,$('glyph-overlay'));
 for(const candidate of data.state.matches){
  if(candidate.status==='ignored'&&candidate.label_id!==selected)continue;
  if(candidate.label_id!==selected&&!$('show-labels').checked)continue;
  const b=candidate.bbox,g=se('g',{'data-label':candidate.label_id,class:candidate.label_id===selected?'selected':''});
  g.append(se('rect',{x:b[0],y:b[1],width:b[2]-b[0],height:b[3]-b[1]}));$('label-overlay').append(g);
 }
 svg.classList.toggle('only-region',$('only-region').checked);
 $('scene-summary').classList.toggle('uncertain',!!r&&(r.status==='needs_review'||r.stale));
 text('scene-label',r?r.text:'先从左侧选择一个特殊字符串');
 text('scene-explanation',!r?'原始字形 + 实际短线 + 目标色块':!region?'目标尚未确定，请查看候选和原图':leaderPoints().length?(r.status==='needs_review'?'候选短引导线 → 候选区域，请对照原图':'原始字形 → 实际短引导线 → 目标区域'):(r?.status==='confirmed'?'原始字形位于已确认区域内':'按文字位置给出的区域建议'));
}

function details(){const r=row();if(!r)return;const region=byRegion.get(actual());text('label-id',r.label_id.startsWith('M-')?'人工补框 '+r.label_id.slice(2,10):r.label_id);text('label-text',r.text);text('method',method(r));text('match-status',preview&&preview!==r.region_id?'正在预览其他候选，尚未保存':status(r));$('match-status').classList.toggle('warning',r.status==='needs_review'||r.stale);text('target-region',region?'区域 '+region.id:'尚未选择目标区域');
 $('note').value=r.note||'';const reasons=r.stale?['框或文字发生变化，请先重新自动匹配。',...r.reasons]:r.reasons;$('reasons').replaceChildren(...reasons.map(t=>el('li',{},t)));
 const small=$('region-preview');small.replaceChildren();if(region){small.append(se('path',{d:region.path,fill:region.color,'fill-rule':'evenodd'}));const b=region.bbox,p=Math.max(b[2]-b[0],b[3]-b[1])*.08+.2;small.setAttribute('viewBox',[b[0]-p,b[1]-p,b[2]-b[0]+2*p,b[3]-b[1]+2*p].join(' '));text('region-color',region.color)}else text('region-color','');
 $('candidates').replaceChildren();for(const c of r.candidates.slice(0,5)){const rr=byRegion.get(c.region_id);if(!rr)continue;const button=el('button',{class:actual()===rr.id?'active':''});button.append(el('span',{class:'swatch',style:'background:'+rr.color}),document.createTextNode((c.basis==='leader'?'引导线候选':'所在色块候选')+' · '+rr.id));button.onclick=()=>{preview=c.region_id;paint();details()};$('candidates').append(button)}
 text('confirm',preview&&preview!==r.region_id?'采用此候选 → 下一项':'关联正确 → 下一项');for(const id of ['confirm','pick','reset','ignore','no-leader'])$(id).disabled=offline||saving||r.stale; $('confirm').disabled=offline||saving||r.stale||!region;
 const crop=originalBounds();if(!offline){
  const src=api('/api/render',{bbox:JSON.stringify(crop),width:1800}),img=$('crop');
  if(img.getAttribute('src')!==src){img.hidden=true;$('crop-loading').hidden=false;text('crop-loading','正在加载 '+r.label_id+' 的原图…');img.onload=()=>{if(img.getAttribute('src')===src){img.hidden=false;$('crop-loading').hidden=true}};img.onerror=()=>text('crop-loading','原图未加载，请点击原图对照重试');img.src=src;}
 }
}
function chooseLabel(id,focus=false){if(colorMode)setColorMode(false);selected=id;preview=null;setPicking(false);list();paint();details();if(focus)focusLabel()}
function setPicking(v){picking=v;viewport.classList.toggle('picking',v);$('pick').classList.toggle('active',v);text('pick',v?'点击目标色块即可保存':'在图上点选其他区域');text('map-hint',v?'在图上点击你要关联的色块 · Esc 取消':'滚轮缩放 · 拖动平移 · 选择字符串后高亮对应色块')}
function setView(v,render=true){view=v;svg.setAttribute('viewBox',v.join(' '));text('zoom',Math.round(fitWidth/v[2]*100)+'%');paint();if(render){clearTimeout(imageTimer);imageTimer=setTimeout(renderDetail,220)}}
function fit(){const c=doc.clip,w=c[2]-c[0],h=c[3]-c[1];fitWidth=w*1.04;setView([c[0]-w*.02,c[1]-h*.02,w*1.04,h*1.04])}
function focusBounds(b,pad=10){const w=Math.max(b[2]-b[0]+pad*2,35),h=Math.max(b[3]-b[1]+pad*2,30),ratio=viewport.clientHeight/viewport.clientWidth;const width=Math.max(w,h/ratio);setView([(b[0]+b[2]-width)/2,(b[1]+b[3]-width*ratio)/2,width,width*ratio])}
function sceneBounds(includeRegion=true){
 const r=row();if(!r)return doc.clip.slice();let points=leaderPoints();
 if(!actual()&&!preview)points=(r.leader_alternatives||[]).flatMap(c=>c.leader_points||[]);
 const xs=[r.bbox[0],r.bbox[2],...points.map(p=>p[0])],ys=[r.bbox[1],r.bbox[3],...points.map(p=>p[1])];
 if(includeRegion){const ids=actual()?[actual()]:(r.candidates||[]).filter(c=>c.basis==='leader').map(c=>c.region_id);
  for(const id of ids){const reg=byRegion.get(id);if(!reg)continue;const b=reg.bbox;if(Math.max(b[2]-b[0],b[3]-b[1])<=Math.max(65,(r.bbox[3]-r.bbox[1])*10)){xs.push(b[0],b[2]);ys.push(b[1],b[3])}}}
 return[Math.min(...xs),Math.min(...ys),Math.max(...xs),Math.max(...ys)];
}
function focusLabel(){const r=row();if(r)focusBounds(sceneBounds(true),Math.max(3,(r.bbox[3]-r.bbox[1])*.65))}
function originalBounds(){const b=sceneBounds(false),r=row(),pad=Math.max(3,(r.bbox[3]-r.bbox[1])*.7),c=doc.clip;return[Math.max(c[0],b[0]-pad),Math.max(c[1],b[1]-pad),Math.min(c[2],b[2]+pad),Math.min(c[3],b[3]+pad)]}
function showOriginal(){if(offline){toast('离线版可查看原始矢量字形；原图对照请打开在线工具。');return}const r=row();if(!r)return toast('先从左侧选择一个字符串。');text('original-title',r.label_id+' · '+r.text+' · 原图对照');const img=$('original-large');img.hidden=true;$('original-loading').hidden=false;img.onload=()=>{img.hidden=false;$('original-loading').hidden=true};img.src=api('/api/render',{bbox:JSON.stringify(originalBounds()),width:3200});$('original-dialog').showModal()}
$('original-compare').onclick=showOriginal;$('crop').parentElement.onclick=showOriginal;$('close-original').onclick=()=>$('original-dialog').close();$('focus-match').onclick=()=>{if(colorMode&&selected)setColorMode(false);focusLabel()};

function point(e){return new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse())}
function zoom(f,p){if(!view)return;const w=view[2]*f;if(w<8||w>fitWidth*3)return;p=p||{x:view[0]+view[2]/2,y:view[1]+view[3]/2};setView([p.x+(view[0]-p.x)*f,p.y+(view[1]-p.y)*f,w,view[3]*f])}
async function image(b,width,target,isDetail){if(offline)return;const seq=isDetail?++renderNumber:0;if(isDetail){detailAbort?.abort();detailAbort=new AbortController();$('loading').hidden=false}try{const res=await fetch(api('/api/render',{bbox:JSON.stringify(b),width}),{signal:isDetail?detailAbort.signal:undefined});if(!res.ok)throw Error('原图加载失败');const bounds=res.headers.get('X-PDF-Bounds').split(',').map(Number),blob=await res.blob();if(isDetail&&seq!==renderNumber)return;const u=URL.createObjectURL(blob);if(isDetail){if(detailURL)URL.revokeObjectURL(detailURL);detailURL=u}else{if(baseURL)URL.revokeObjectURL(baseURL);baseURL=u}target.setAttribute('href',u);for(const[k,v]of Object.entries({x:bounds[0],y:bounds[1],width:bounds[2]-bounds[0],height:bounds[3]-bounds[1]}))target.setAttribute(k,v);target.setAttribute('preserveAspectRatio','none')}catch(e){if(e.name!=='AbortError')toast(e.message,true)}finally{if(isDetail&&seq===renderNumber)$('loading').hidden=true}}
function renderDetail(){if(!doc||!view)return;const c=doc.clip,b=[Math.max(c[0],view[0]),Math.max(c[1],view[1]),Math.min(c[2],view[0]+view[2]),Math.min(c[3],view[1]+view[3])];if(b[2]>b[0]&&b[3]>b[1])image(b,Math.min(2400,viewport.clientWidth*devicePixelRatio),$('detail'),true)}
async function load(){let value;if(offline)value=embedded;else{const res=await fetch(api('/api/associations'));value=await res.json();if(!res.ok)throw Error(value.error)}data=value;byRegion=new Map(data.regions.map(r=>[r.id,r]));$('regions').replaceChildren(...data.regions.map(r=>se('path',{d:r.path,fill:r.color,'data-region':r.id,'fill-rule':'evenodd'})));stats();list();if(selected&&!row())selected=null;if(!selected){const items=filtered();selected=items[0]?.label_id||data.state.matches[0]?.label_id}preview=null;paint();details();if(colorMode)colorDetails();if(data.stale_count)toast(`有 ${data.stale_count} 项输入已变化，请重新自动匹配。`,true)}
async function post(path,body){const res=await fetch(api(path),{method:'POST',headers:{'Content-Type':'application/json','X-Review-Token':token},body:JSON.stringify(body)});const v=await res.json();if(!res.ok)throw Error(v.error||'保存失败');return v}
async function saveChoice(action,region,next=false){const r=row();if(offline||!r||saving)return;const note=$('note').value,candidate=preview?currentCandidate():null;const items=filtered(),index=items.findIndex(v=>v.label_id===selected),nextId=items[index+1]?.label_id||items[0]?.label_id;saving=true;details();text('saved','正在保存…');try{await post('/api/association-choice',{label_id:r.label_id,region_id:region,action,revision:data.state.revision,note,candidate_leader_path_ids:(action==='choose'||action==='confirm')&&candidate?.basis==='leader'?candidate.leader_path_ids:undefined});await load();setPicking(false);if(next&&nextId&&nextId!==r.label_id)chooseLabel(nextId,true);toast('关联已保存。')}catch(e){toast(e.message,true);text('saved','保存失败，请刷新检查')}finally{saving=false;details()}}
$('no-leader').onclick=()=>{const r=row(),direct=r?.candidates.find(c=>c.basis==='direct');if(direct)saveChoice('direct',direct.region_id);else if(actual())saveChoice('direct',actual())};
$('confirm').onclick=()=>saveChoice(preview&&preview!==row()?.region_id?'choose':'confirm',actual(),true);$('pick').onclick=()=>{if(row())setPicking(!picking)};$('reset').onclick=()=>saveChoice('reset',null);$('ignore').onclick=()=>saveChoice('ignore',null,true);
$('next').onclick=()=>{const rows=filtered();if(!rows.length)return;const i=rows.findIndex(r=>r.label_id===selected);chooseLabel(rows[(i+1)%rows.length].label_id,true)};
$('fit').onclick=fit;$('zoom-in').onclick=()=>zoom(.75);$('zoom-out').onclick=()=>zoom(1/.75);$('show-region').onclick=()=>{const r=byRegion.get(colorMode?colorRegion:actual());if(r)focusBounds(r.bbox,Math.max(r.bbox[2]-r.bbox[0],r.bbox[3]-r.bbox[1])*.05)};$('only-region').onchange=paint;$('show-labels').onchange=paint;
$('search').oninput=list;$('filter').onchange=()=>{list();const first=filtered()[0];if(first)chooseLabel(first.label_id,false)};
svg.addEventListener('pointerdown',e=>{if(!doc||e.button!==0)return;drag={x:e.clientX,y:e.clientY,view:view.slice(),scale:svg.getScreenCTM().a,target:e.target,moved:false};svg.setPointerCapture(e.pointerId)});
svg.addEventListener('pointermove',e=>{if(!doc)return;if(drag){const dx=e.clientX-drag.x,dy=e.clientY-drag.y;if(Math.hypot(dx,dy)>4)drag.moved=true;if(drag.moved)setView([drag.view[0]-dx/drag.scale,drag.view[1]-dy/drag.scale,drag.view[2],drag.view[3]],false);return}
 if(colorMode){if(!colorPinned)setColorRegion(e.target.closest('[data-region]')?.dataset.region||null);return}
 if(!picking){$('hover-tip').hidden=true;return}
 const target=e.target.closest('[data-region]');for(const p of $('regions').querySelectorAll('.hovered'))p.classList.remove('hovered');if(target){target.classList.add('hovered');const region=byRegion.get(target.dataset.region);text('region-hover',region.id+' · '+region.color);text('hover-tip',(picking?'点击关联此区域：':'区域：')+region.id);$('hover-tip').style.left=Math.min(e.clientX-viewport.getBoundingClientRect().left+12,viewport.clientWidth-190)+'px';$('hover-tip').style.top=e.clientY-viewport.getBoundingClientRect().top+15+'px';$('hover-tip').hidden=false}else $('hover-tip').hidden=true;
});
svg.addEventListener('pointerup',e=>{const d=drag;drag=null;if(!d)return;if(d.moved){clearTimeout(imageTimer);imageTimer=setTimeout(renderDetail,100);return}const label=d.target.closest('[data-label]'),region=d.target.closest('[data-region]');if(colorMode){if(region){const id=region.dataset.region;colorPinned=!(colorPinned&&colorRegion===id);setColorRegion(id,true)}else if(!colorPinned)setColorRegion(null);return}if(picking&&region)saveChoice('choose',region.dataset.region);else if(label)chooseLabel(label.dataset.label,false)});
svg.addEventListener('pointercancel',()=>drag=null);viewport.addEventListener('pointerleave',()=>{$('hover-tip').hidden=true;if(colorMode&&!colorPinned&&!drag)setColorRegion(null)});viewport.addEventListener('wheel',e=>{if(!doc)return;e.preventDefault();zoom(Math.exp(Math.max(-100,Math.min(100,e.deltaY))*.002),point(e))},{passive:false});
window.addEventListener('keydown',e=>{if(e.key==='Escape'){if(colorMode){colorPinned=false;setColorRegion(null)}else setPicking(false);return}if(['INPUT','TEXTAREA','SELECT'].includes(document.activeElement.tagName))return;if(e.code==='Space')e.preventDefault();if(e.key.toLowerCase()==='n')$('next').click()});window.addEventListener('resize',()=>{if(doc){paint();clearTimeout(imageTimer);imageTimer=setTimeout(renderDetail,250)}});
async function download(format){try{const res=await fetch(api('/api/export-associations',{format}));if(!res.ok)throw Error((await res.json()).error);const blob=await res.blob(),u=URL.createObjectURL(blob),a=el('a',{href:u,download:format==='geojson'?'带标签区域-PDF坐标.geojson':'字符串与区域对应关系.json'});a.click();setTimeout(()=>URL.revokeObjectURL(u),2000)}catch(e){toast(e.message,true)}}
$('export-json').onclick=()=>download('json');$('export-geo').onclick=()=>download('geojson');
$('recompute').onclick=async()=>{if(saving)return;$('progress').showModal();$('close-progress').hidden=true;text('progress-text','正在提取可见色块与短引导线，保留输入未变的人工确认…');$('recompute').disabled=true;try{const job=await post('/api/associate',{});for(;;){await new Promise(r=>setTimeout(r,1000));const value=await(await fetch('/api/jobs/'+job.id)).json();text('progress-text',value.message);if(value.status==='failed')throw Error(value.message);if(value.status==='complete')break}await load();$('progress').close();toast('自动匹配已更新，输入未变的人工选择已保留。')}catch(e){text('progress-text',e.message);$('close-progress').hidden=false}finally{$('recompute').disabled=false}};$('close-progress').onclick=()=>$('progress').close();

function linksForRegion(id){return (data?.state.matches||[]).filter(r=>r.region_id===id&&!r.stale&&r.status!=='ignored')}
function setColorMode(value){
 colorMode=value;setPicking(false);$('main-layout').classList.toggle('color-view',value);$('color-details').hidden=!value;
 $('color-mode').classList.toggle('active',value);$('match-mode').classList.toggle('active',!value);svg.classList.toggle('color-mode',value);svg.classList.toggle('inspect-mode',!value);
 document.querySelector('h1').textContent=value?'彩色区域与字符串查看器':'字符串与区域 · 自动匹配';
 text('map-hint',value?'鼠标悬停查看色块与对应字符串 · 点击固定 · Esc 取消':'滚轮缩放 · 拖动平移 · 选择字符串后高亮对应色块');
 if(data){if(value){colorPinned=false;setColorRegion(null,true)}else{colorRegion=null;svg.classList.remove('color-selected');for(const p of $('regions').children)p.classList.remove('color-active');paint();details()}}
}
function setColorRegion(id,force=false){if(colorRegion===id&&!force)return;colorRegion=id;paintColors();colorDetails()}
function paintColors(){
 if(!data)return;svg.classList.add('color-mode');svg.classList.toggle('color-selected',!!colorRegion);svg.classList.toggle('only-region',$('only-region').checked);
 for(const path of $('regions').children){path.classList.toggle('color-active',path.dataset.region===colorRegion);path.classList.remove('hovered')}
 $('active-region').replaceChildren();$('leader-overlay').replaceChildren();$('label-overlay').replaceChildren();$('glyph-overlay').replaceChildren();$('candidate-regions').replaceChildren();
 const region=byRegion.get(colorRegion);if(!region)return;$('active-region').append(se('path',{d:region.path,fill:region.color,'fill-rule':'evenodd'}));
 if(!$('color-links').checked)return;const scale=svg.getScreenCTM()?.a||1;
 for(const r of linksForRegion(colorRegion)){
  const b=r.bbox,g=se('g');g.append(se('rect',{x:b[0],y:b[1],width:b[2]-b[0],height:b[3]-b[1]}));
  $('label-overlay').append(g);addOriginalGlyphs(r,$('glyph-overlay'));
  drawLeader(r.leader_points||[],r.status==='needs_review');
 }
}
function colorDetails(){
 const region=byRegion.get(colorRegion);text('color-pin-state',colorPinned?'已固定 · Esc 取消':'悬停查看');text('color-region-id',region?region.id:'尚未选择色块');
 const small=$('color-preview');small.replaceChildren();$('color-labels').replaceChildren();
 if(!region){text('color-hex','—');text('color-rgb','—');$('color-swatch').style.background='transparent';text('color-label-count','对应字符串');$('color-labels').append(el('p',{class:'muted'},'鼠标移到色块上，即可查看其匹配的字符串。'));return}
 small.append(se('path',{d:region.path,fill:region.color,'fill-rule':'evenodd'}));const b=region.bbox,p=Math.max(b[2]-b[0],b[3]-b[1])*.08+.1;small.setAttribute('viewBox',[b[0]-p,b[1]-p,b[2]-b[0]+p*2,b[3]-b[1]+p*2].join(' '));
 text('color-hex',region.color);text('color-rgb','RGB '+region.rgb.join(' · '));$('color-swatch').style.background=region.color;
 const rows=linksForRegion(region.id);text('color-label-count','对应字符串（'+rows.length+'）');
 for(const r of rows){const item=el('div',{class:'color-label','data-linked-label':r.label_id});item.append(el('div',{class:'word'},r.text||'未录入文字'),el('div',{class:'meta'},r.label_id+' · '+method(r)+' · '+status(r)));
  const button=el('button',{},'查看这条对应关系');button.onclick=()=>{setColorMode(false);chooseLabel(r.label_id,true)};item.append(button);$('color-labels').append(item)}
 if(!rows.length)$('color-labels').append(el('p',{class:'muted'},'目前没有有效的字符串对应此色块。可在字符串匹配中检查或点选修正。'));
 text('region-hover',region.id+' · '+rows.length+' 个对应字符串');
}
$('color-mode').onclick=()=>setColorMode(true);$('match-mode').onclick=()=>setColorMode(false);$('color-links').onchange=paintColors;
$('release-color').onclick=()=>{colorPinned=false;setColorRegion(null,true)};
$('download-colors').onclick=async()=>{try{
 let html;if(offline){const clone=document.documentElement.cloneNode(true);html='<!doctype html>\n'+clone.outerHTML}else{
  const [template,css,js]=await Promise.all([fetch('/regions.html').then(r=>r.text()),fetch('/regions.css').then(r=>r.text()),fetch('/regions.js').then(r=>r.text())]);
  const latest=await(await fetch(api('/api/associations'))).json();if(latest.error)throw Error(latest.error);latest.online_url=location.origin+'/regions.html?project='+encodeURIComponent(project);
  const encoded=JSON.stringify(latest).replaceAll('<','\\u003c');
  html=template.replace('<link rel="stylesheet" href="/regions.css">',()=>'<style>'+css+'</style>').replace('<script id="embedded-color-data" type="application/json">null</script>',()=>'<script id="embedded-color-data" type="application/json">'+encoded+'</script>').replace('<script src="/regions.js"></script>',()=>'<script>'+js.replaceAll('</script','<\\/script')+'</script>');
 }
 const u=URL.createObjectURL(new Blob([html],{type:'text/html;charset=utf-8'})),a=el('a',{href:u,download:'彩色区域与字符串查看器.html'});a.click();setTimeout(()=>URL.revokeObjectURL(u),2000);
}catch(e){toast(e.message,true)}};

(async()=>{try{const p=offline?{document:embedded.document}:await(await fetch(api('/api/project'))).json();if(p.error)throw Error(p.error);token=p.token;doc=p.document;document.body.classList.toggle('offline',offline);$('back').href=offline?(embedded.online_url||'#'):('/?project='+encodeURIComponent(project));if(offline){text('back','打开在线匹配工具');text('offline-note','离线快照 · 关联版本 '+embedded.state.revision+'。离线浏览不会修改在线结果。');$('offline-note').hidden=false;$('crop').parentElement.hidden=true;}setColorMode(colorMode);text('document',`${doc.name} · 第 ${doc.page} 页 · 使用当前保留的核对框`);document.title=doc.name+' · 字符串与区域';const c=doc.clip;for(const[k,v]of Object.entries({x:c[0],y:c[1],width:c[2]-c[0],height:c[3]-c[1]}))$('clip-rect').setAttribute(k,v);fit();await image(doc.clip,2200,$('base'),false);await load();if(colorMode){selected=null;colorRegion=null;paintColors();colorDetails()}const requested=new URLSearchParams(location.search).get('label');if(requested&&data.state.matches.some(r=>r.label_id===requested))chooseLabel(requested,true);else if(!colorMode&&row())focusLabel()}catch(e){toast(e.message,true);text('saved','请先点击重新自动匹配')}})();
})();
