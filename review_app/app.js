'use strict';
(()=>{
const $=id=>document.getElementById(id), NS='http://www.w3.org/2000/svg';
let doc,baseline,byBase,state,project,token,selected=new Set(),view,fitWidth,tool='select',space=false,gesture=null,gridId=null,gridMode=false;
let history=[],future=[],generation=0,savedGeneration=0,saving=false,saveBlocked=false,saveTimer,imageTimer,imageAbort,overviewURL,detailURL,renderSeq=0,projects=[];
const svg=$('map'),viewport=$('map-viewport');
const compact=new URLSearchParams(location.search).get('advanced')!=='1';document.body.classList.toggle('compact',compact);
$('open-links').onclick=async()=>{try{await save();location.href='/links.html?'+new URLSearchParams({project,label:[...selected][0]||'S0066'})}catch(e){message(e.message,true)}};
$('toggle-layout').textContent=compact?'完整核对工具':'简洁核对';
$('toggle-layout').onclick=async()=>{try{await save();const u=new URL(location.href);if(compact)u.searchParams.set('advanced','1');else u.searchParams.delete('advanced');location.href=u}catch(e){message(e.message,true)}};
if(!compact)$('filter').value='pending';
else $('backup').textContent='导出字符串备份';
let leaderData,leaderById=new Map(),leaderLoading=false,leaderSaving=false,leaderRefreshSeq=0,showWeakLines=false;
function leaderRow(r){const m=leaderById.get(r?.id);if(!m)return null;const stale=JSON.stringify(m.bbox)!==JSON.stringify(r.bbox)||m.review?.stale;return {...m,stale,review:stale?{}:m.review}}
function validCandidates(m){return (m?.candidates||[]).filter(c=>![c.id,...(c.alias_ids||[])].some(id=>(m?.review?.rejected||[]).includes(id)))}
async function loadLeaders(){
 const seq=++leaderRefreshSeq;leaderLoading=true;
 try{const res=await fetch(url('/api/leaders'));const data=await res.json();if(!res.ok)throw Error(data.error||'引导线加载失败');if(seq!==leaderRefreshSeq)return;leaderData=data;leaderById=new Map(data.matches.map(m=>[m.label_id,m]));paintLeaders();renderLeaderDetails();renderList()}
 catch(e){message(e.message,true)}finally{if(seq===leaderRefreshSeq)leaderLoading=false}
}
async function leaderAction(action,extra={}){
 const r=rowsSelected()[0];if(!r||selected.size!==1||leaderSaving)return;
 leaderSaving=true;renderLeaderDetails();
 try{await save();if(!leaderData)await loadLeaders();if(!leaderData)throw Error('请先加载引导线');const data=await post('/api/leader-review',{label_id:r.id,revision:leaderData.revision,action,...extra});++leaderRefreshSeq;leaderData=data;leaderById=new Map(data.matches.map(m=>[m.label_id,m]));paintLeaders();renderList();showSave('框与引导线均已保存')}
 catch(e){message(e.message,true)}finally{leaderSaving=false;renderLeaderDetails()}
}
function paintLeaders(){
 const group=$('leaders-overlay');group.replaceChildren();if(!state||!$('show-leaders').checked)return;
 const selectedOnly=selected.size===1,scale=screenScale(),shown=new Set();
 for(const r of state.annotations){
  if(r.box_status==='rejected'||r.category==='auxiliary'||(selectedOnly&&!selected.has(r.id)))continue;
  const m=leaderRow(r);if(!m||m.stale||m.review?.status==='none')continue;
  const chosen=m.review?.selected||[],lines=chosen.length?chosen:validCandidates(m).filter(c=>!c.warnings.length||(selectedOnly&&showWeakLines));
  lines.forEach((line,i)=>{if(shown.has(line.id))return;shown.add(line.id);const d=(line.segments||[line.points]).map(pp=>'M'+pp.map(p=>p.join(',')).join('L')).join(''),cls=chosen.length?(m.review.status==='confirmed'?'confirmed':'chosen'):'';
   group.append(svgEl('path',{d,class:'line-halo'}),svgEl('path',{d,class:cls}));
   if(selectedOnly&&!chosen.length){const p=line.points[line.points.length-1],text=svgEl('text',{x:p[0]+5/scale,y:p[1]-5/scale,style:`font-size:${12/scale}px;stroke-width:${3/scale}px`});text.textContent=validCandidates(m).findIndex(c=>c.id===line.id)+1;group.append(text)}
  });
 }
}
function renderLeaderDetails(){
 const rows=rowsSelected(),panel=$('leader-review');panel.hidden=rows.length!==1;const options=$('leader-options');options.replaceChildren();if(rows.length!==1)return;
 const r=rows[0],m=leaderRow(r),review=m?.review||{},cs=validCandidates(m);
 const widthInfo=leaderData?.width_profile?.widths?.length?'参考线宽 '+leaderData.width_profile.widths.map(w=>(+w.toFixed(3))+' 点').join(' / ')+'。':'';
 $('leader-status').textContent=(review.status==='none'?'已人工确认：没有引导线':review.status==='confirmed'?'已人工确认：有引导线':m?.stale?'框已改变，请重新加载附近候选':!m?(leaderLoading?'正在加载短线候选…':'此框尚未检测引导线'):!cs.length?'未检出候选，请看原图判断是否漏检':`检出 ${cs.length} 条候选，可多选，再确认。`)+(widthInfo?' '+widthInfo:'');
 const weak=cs.filter(c=>c.warnings.length),extra=make('details'),summary=make('summary',{},`更多疑似短线（${weak.length}）`);extra.open=showWeakLines;extra.append(summary);extra.ontoggle=()=>{const changed=showWeakLines!==extra.open;showWeakLines=extra.open;paintLeaders();if(changed)focusBox(r.bbox)};
 for(const [i,c] of cs.entries()){
  const line=make('div',{class:'line-option'}),chosen=(review.selected||[]).some(s=>s.id===c.id),button=make('button',{class:chosen?'chosen':'',title:'点击选择，再次点击取消'},`${chosen?'✓ ':''}${i+1} · 线宽 ${+c.width.toFixed(3)}${c.width_consistent?'（一致）':''}${c.warnings.length?' · '+c.warnings.join('；'):''}`);
  button.onclick=()=>leaderAction('choose',{candidate_id:c.id});const reject=make('button',{class:'exclude-line',title:'排除此短线候选'},'排除');reject.onclick=()=>leaderAction('reject',{candidate_id:c.id});button.disabled=reject.disabled=leaderSaving;line.append(button,reject);(c.warnings.length?extra:options).append(line);
 }
 if(weak.length)options.append(extra);
 if(review.selected?.some(c=>c.origin==='manual'))options.append(make('div',{class:'small'},'已手动补线，可确认或重新补线。'));
 $('confirm-leader').disabled=leaderSaving||!review.selected?.length||r.box_status==='rejected';
 for(const id of ['no-leader','manual-leader','reset-leader'])$(id).disabled=leaderSaving||r.box_status==='rejected'||r.category==='auxiliary';
}
$('confirm-leader').onclick=()=>leaderAction('confirm');$('no-leader').onclick=()=>leaderAction('none');$('reset-leader').onclick=()=>leaderAction('reset');
function lineTool(){if(selected.size!==1)return message('先选择一个字符串，再补引导线。');setTool('line');message('在原图上从线的一端拖到另一端。补线先作为待确认记录。')}
$('line-tool').onclick=lineTool;$('manual-leader').onclick=lineTool;$('show-leaders').onchange=paintLeaders;
const clone=v=>JSON.parse(JSON.stringify(v));
const row=id=>state.annotations.find(r=>r.id===id);
const rowsSelected=()=>state.annotations.filter(r=>selected.has(r.id));
const base=r=>byBase.get(r.id);
function url(path,extra={}){return path+'?'+new URLSearchParams({project,...extra})}
function snapshot(){return {schema:state.schema,document_sha256:state.document_sha256,project_id:state.project_id,annotations:clone(state.annotations),coverage:state.coverage.slice()}}
function message(text,error=false){$('message').textContent=text;$('message').classList.toggle('error',error);$('message').hidden=false;clearTimeout(message.timer);message.timer=setTimeout(()=>$('message').hidden=true,error?15000:5500)}
function showSave(text,error=false){$('save-status').textContent=text;$('save-status').classList.toggle('error',error)}
function draftKey(){return 'geology-review-draft:'+doc.id}
function keepDraft(){try{localStorage.setItem(draftKey(),JSON.stringify({base_revision:state.revision,data:snapshot()}))}catch(e){message('浏览器临时备份不可用；核对仍会保存到工程文件夹。',true)}}
function commit(action,before){
 history.push(before||commit.before);if(history.length>70)history.shift();future=[];generation++;state.updated_at=new Date().toISOString();
 for(const r of rowsSelected())r.updated_at=state.updated_at;
 keepDraft();paint();renderList();renderDetails();stats();$('undo').disabled=!history.length;$('redo').disabled=!future.length;
 clearTimeout(saveTimer);saveTimer=setTimeout(()=>queueSave(action),450);showSave('有修改，正在等待保存…');
}
function edit(action,fn){const before=snapshot();fn();commit(action,before)}
async function save(action='edit'){
 clearTimeout(saveTimer);if(saveBlocked)throw Error('保存发生版本冲突，请先导出本页备份再刷新。');
 if(saving){await new Promise(resolve=>setTimeout(resolve,80));return save(action)}
 if(generation===savedGeneration)return;
 saving=true;const g=generation,payload=snapshot();showSave('正在保存到工程文件夹…');
 try{
  const response=await fetch(url('/api/save'),{method:'POST',headers:{'Content-Type':'application/json','X-Review-Token':token},body:JSON.stringify({state:payload,revision:state.revision,action})});
  const result=await response.json();if(!response.ok){if(response.status===409)saveBlocked=true;throw Error(result.error||'保存失败')}
  state.revision=result.revision;state.updated_at=result.updated_at;savedGeneration=g;
  loadLeaders();
  if(generation===g){try{localStorage.removeItem(draftKey())}catch(e){}showSave('已保存 · 版本 '+state.revision)}else keepDraft();
 }catch(e){keepDraft();showSave('未保存 · 请导出备份',true);message(e.message,true);throw e}
 finally{saving=false}
 if(generation!==savedGeneration)return save('continued_edit');
}
function queueSave(action){save(action).catch(()=>{})}
function undo(redo=false){
 const from=redo?future:history,to=redo?history:future;if(!from.length)return;
 const next=from.pop();to.push(snapshot());state.annotations=next.annotations;state.coverage=next.coverage;selected=new Set([...selected].filter(id=>row(id)));
 generation++;keepDraft();refresh();queueSave(redo?'redo':'undo');
}
function stats(){
 const a=state.annotations;$('count-pending').textContent=a.filter(r=>r.box_status==='pending'&&r.category!=='auxiliary').length;
 $('count-confirmed').textContent=a.filter(r=>r.box_status==='confirmed'&&r.category==='target').length;
 $('count-text').textContent=a.filter(r=>r.box_status==='confirmed'&&r.category==='target'&&r.text_status==='confirmed').length;
 $('count-rejected').textContent=a.filter(r=>r.box_status==='rejected').length;$('count-coverage').textContent=state.coverage.length+' / '+doc.grid.length;
 $('selection-count').textContent=selected.size?'已选择 '+selected.size+' 个框':'未选择框';$('undo').disabled=!history.length;$('redo').disabled=!future.length;
}
function filtered(){
 const q=$('search').value.trim().toLowerCase(),f=$('filter').value;
 return state.annotations.filter(r=>{
  const b=base(r),high=b?.risk.level==='high'||r.origin==='manual';let ok=true;
  if(f==='pending')ok=r.box_status==='pending'&&r.category!=='auxiliary';
  if(f==='active')ok=r.box_status!=='rejected'&&r.category!=='auxiliary';
  if(f.startsWith('line-')){const m=leaderRow(r),done=!m?.stale&&['none','confirmed'].includes(m?.review?.status);ok=r.box_status!=='rejected'&&r.category!=='auxiliary';if(f==='line-missing')ok=ok&&!!m&&!m.stale&&!done&&!validCandidates(m).length;if(f==='line-pending')ok=ok&&!done;if(f==='line-confirmed')ok=ok&&done}
  if(f==='high')ok=r.box_status==='pending'&&r.category!=='auxiliary'&&high;
  if(f==='low')ok=r.box_status==='pending'&&r.category==='target'&&!high;
  if(f==='confirmed')ok=r.box_status==='confirmed'&&r.category==='target';
  if(f==='text-pending')ok=r.box_status==='confirmed'&&r.category==='target'&&r.text_status!=='confirmed';
  if(f==='auxiliary')ok=r.category==='auxiliary'&&r.box_status!=='rejected';
  if(f==='rejected')ok=r.box_status==='rejected';
  return ok&&(!q||[r.id,r.text,b?.suggestion||'',r.note].join(' ').toLowerCase().includes(q));
 }).sort((a,b)=>Number(base(b)?.risk.level==='high')-Number(base(a)?.risk.level==='high')||a.bbox[1]-b.bbox[1]||a.bbox[0]-b.bbox[0]);
}
function make(tag,attrs={},text){const el=document.createElement(tag);for(const [k,v]of Object.entries(attrs))el.setAttribute(k,v);if(text!==undefined)el.textContent=text;return el}
function renderList(){
 const list=$('candidate-list'),items=filtered();list.replaceChildren();$('list-count').textContent=items.length+' 项';
 for(const r of items){
  const el=make('div',{'class':'candidate '+r.box_status+(selected.has(r.id)?' selected':''),'role':'listitem','data-id':r.id,'tabindex':'0'});
  const check=make('input',{'type':'checkbox','aria-label':'选择 '+r.id});check.checked=selected.has(r.id);check.onclick=e=>{e.stopPropagation();select(r.id,true,false)};
  const content=make('div',{'class':'candidate-content'}),head=make('div',{'class':'candidate-head'});head.append(make('span',{},r.id),make('span',{},r.origin==='manual'?'人工补框':r.category==='auxiliary'?'辅助':r.category==='uncertain'?'疑似':'自动检测'));
  const txt=make('div',{'class':'candidate-text'},r.text||base(r)?.suggestion||'未录入文字');
  const reason=r.box_status==='confirmed'?'框已确认'+(r.text_status==='confirmed'?' · 文字已确认':' · 文字待核对'):r.box_status==='rejected'?'已删除，可恢复':base(r)?.risk.reasons[0]||'人工新增，待确认';
  if(compact){const m=leaderRow(r),s=m?.review?.status;head.lastChild.textContent=s==='none'?'已确认无线':s==='confirmed'?'引导线已确认':m&&!m.stale?(validCandidates(m).length?'有短线候选':'未检出引导线'):'待检查引导线'}
  content.append(head,txt,make('div',{'class':'candidate-reason'},reason));el.append(check,content);el.onclick=e=>select(r.id,e.shiftKey,true);
  el.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();select(r.id,e.shiftKey,true)}};list.append(el);
 }
 if(!items.length)list.append(make('div',{'class':'empty','style':'padding:16px'},'此筛选没有候选。可切换列表或进入分格查漏。'));
}
function select(id,append=false,locate=false){
 showWeakLines=false;
 if(!append)selected.clear();if(append&&selected.has(id))selected.delete(id);else selected.add(id);
 paint();renderList();renderDetails();stats();if(locate&&selected.size===1)focusBox(row(id).bbox);
}
function svgEl(tag,attrs={}){const el=document.createElementNS(NS,tag);for(const [k,v]of Object.entries(attrs))el.setAttribute(k,v);return el}
function screenScale(){return svg.getScreenCTM()?.a||1}
function paint(){
 if(!state)return;
 const boxes=$('boxes');boxes.replaceChildren();$('handles').replaceChildren();const shown=$('show-boxes').checked;const scale=screenScale(),size=8/scale;
 if(shown)for(const r of state.annotations){
  const isSelected=selected.has(r.id);
  if(r.box_status==='rejected'&&$('filter').value!=='rejected'&&!isSelected)continue;
  if(r.category==='auxiliary'&&!$('show-aux').checked&&$('filter').value!=='auxiliary'&&!isSelected)continue;
  const b=r.bbox,g=svgEl('g',{'data-id':r.id,'class':[r.category,r.box_status,base(r)?.risk.level,isSelected?'selected':''].filter(Boolean).join(' ')});
  g.append(svgEl('rect',{x:b[0],y:b[1],width:b[2]-b[0],height:b[3]-b[1]}));
  if(view[2]<doc.clip[2]-doc.clip[0]||isSelected){const t=svgEl('text',{x:b[0],y:b[1]-3/scale,style:`font-size:${11/scale}px;stroke-width:${2.5/scale}px`});t.textContent=r.id.startsWith('M-')?'M-'+r.id.slice(2,10):r.id;g.append(t)}
  boxes.append(g);
 }
 const ss=rowsSelected();if(shown&&ss.length===1&&ss[0].box_status!=='rejected'&&tool==='select'){
  const b=ss[0].bbox;
  const pts=[[b[0],b[1]],[b[2],b[1]],[b[2],b[3]],[b[0],b[3]]];
  pts.forEach(([x,y],i)=>$('handles').append(svgEl('rect',{x:x-size/2,y:y-size/2,width:size,height:size,'data-handle':i,'data-id':ss[0].id,style:`cursor:${i%2?'nesw':'nwse'}-resize`})))
 }
 paintGrid();
 paintLeaders();
}
function paintGrid(){const group=$('grid-overlay');group.replaceChildren();if(!gridMode||!$('show-grid').checked)return;const scale=screenScale();
 for(const cell of doc.grid){const b=cell.bbox,done=state.coverage.includes(cell.id),g=svgEl('g');
  g.append(svgEl('rect',{x:b[0],y:b[1],width:b[2]-b[0],height:b[3]-b[1],fill:done?'rgba(33,109,89,.06)':'none',stroke:cell.id===gridId?'#216d59':'#82948a','stroke-width':cell.id===gridId?2:1,'stroke-dasharray':'5 5','vector-effect':'non-scaling-stroke'}));
  const t=svgEl('text',{x:b[0]+6/scale,y:b[1]+16/scale,fill:'#216d59',style:`font:${12/scale}px sans-serif;paint-order:stroke;stroke:white;stroke-width:${3/scale}px`});t.textContent=cell.id+(done?' ✓':'');g.append(t);group.append(g)}
}
function renderDetails(){
 renderLeaderDetails();
 const rows=rowsSelected();$('detail-panel').hidden=!rows.length;$('empty-detail').hidden=!!rows.length;$('origin-badge').hidden=rows.length!==1;
 if(!rows.length){$('selected-title').textContent='选择一个字符串';return}
 $('single-fields').hidden=rows.length!==1;$('multi-note').hidden=rows.length===1;$('crop-image').parentElement.hidden=rows.length!==1;
 $('confirm-text').disabled=rows.length!==1;$('confirm-both').disabled=rows.length!==1;$('confirm-box').textContent=rows.length===1?'确认框 Y':`确认所选 ${rows.length} 个框`;
 if(rows.length!==1){$('selected-title').textContent=`已选择 ${rows.length} 项`;$('multi-note').textContent='可批量确认框或删除。文字仍保持各自的核对状态。';return}
 const r=rows[0],b=base(r);$('selected-title').textContent=r.id;$('origin-badge').textContent=r.origin==='manual'?'人工补框':'自动候选';
 $('box-status').textContent={pending:'框：待核对',confirmed:'框：已确认',rejected:'框：已删除'}[r.box_status];$('text-status').textContent='文字：'+(r.text_status==='confirmed'?'已确认':'待核对');
 $('label-text').value=r.text;$('label-category').value=r.category;$('label-note').value=r.note;$('suggestion').textContent=b?.suggestion||'无';$('use-suggestion').disabled=!b?.suggestion;
 ['x0','y0','x1','y1'].forEach((v,i)=>$('box-'+v).value=Math.round(r.bbox[i]*1000)/1000);
 $('risk-reasons').replaceChildren(...(b?.risk.reasons||['这是人工新增框，请确认范围和文字。']).map(text=>make('li',{},text)));
 $('character-evidence').replaceChildren(...(b?.characters||[]).map(c=>make('div',{'class':'evidence-row'},`${c.char||'□'}（建议 ${c.suggestion||c.shape_matches?.[0]?.[0]||'—'}） · ${c.position||'normal'} · ${c.accepted?'字符检查通过':'待核对'}\n候选：${(c.topk||c.shape_matches||[]).map(x=>x[0]).join(' / ')}`)));
 const box=cropBox(r.bbox);$('crop-image').src=url('/api/render',{bbox:JSON.stringify(box),width:900});
}
function cropBox(b){const h=b[3]-b[1],pad=Math.max(1,h*.6);return [Math.max(doc.clip[0],b[0]-pad),Math.max(doc.clip[1],b[1]-pad),Math.min(doc.clip[2],b[2]+pad),Math.min(doc.clip[3],b[3]+pad)]}
function refresh(){paint();renderList();renderDetails();stats();renderGridList()}
function setView(v,render=true){view=v;svg.setAttribute('viewBox',v.join(' '));$('zoom-level').textContent=Math.round(fitWidth/view[2]*100)+'%';paint();if(render){$('loading-image').hidden=false;clearTimeout(imageTimer);imageTimer=setTimeout(renderDetail,220)}}
function fit(){const b=doc.clip,w=b[2]-b[0],h=b[3]-b[1];fitWidth=w*1.04;setView([b[0]-w*.02,b[1]-h*.02,w*1.04,h*1.04])}
function focusBox(b){const current=rowsSelected()[0],m=leaderRow(current),lines=m&&!m.stale&&m.review?.status!=='none'?(m.review?.selected?.length?m.review.selected:validCandidates(m).filter(c=>showWeakLines||!c.warnings.length)):[];const ps=lines.flatMap(l=>l.points),bb=[Math.min(b[0],...ps.map(p=>p[0])),Math.min(b[1],...ps.map(p=>p[1])),Math.max(b[2],...ps.map(p=>p[0])),Math.max(b[3],...ps.map(p=>p[1]))];const cx=(bb[0]+bb[2])/2,cy=(bb[1]+bb[3])/2;const ratio=viewport.clientHeight/viewport.clientWidth,w=Math.max(compact?22:42,(bb[2]-bb[0])*2.1,(bb[3]-bb[1])*2.1/ratio);setView([cx-w/2,cy-w*ratio/2,w,w*ratio])}
function point(e){return new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse())}
function zoom(factor,p){const w=view[2]*factor;if(w<8||w>fitWidth*3)return;p=p||{x:view[0]+view[2]/2,y:view[1]+view[3]/2};setView([p.x+(view[0]-p.x)*factor,p.y+(view[1]-p.y)*factor,w,view[3]*factor])}
function setTool(v){tool=v;viewport.classList.toggle('drawing',v!=='select');$('select-tool').classList.toggle('active',v==='select');$('draw-tool').classList.toggle('active',v==='draw');$('line-tool').classList.toggle('active',v==='line');$('scope-tool').classList.toggle('active',v==='scope');paint();if(v==='scope')message('在原图上框选新的检测范围。会建立新工程，保留当前核对结果。')}
function clampedBox(b){const c=doc.clip;return [Math.max(c[0],Math.min(c[2],b[0])),Math.max(c[1],Math.min(c[3],b[1])),Math.max(c[0],Math.min(c[2],b[2])),Math.max(c[1],Math.min(c[3],b[3]))]}
function normalized(a,b){return [Math.min(a.x,b.x),Math.min(a.y,b.y),Math.max(a.x,b.x),Math.max(a.y,b.y)]}
svg.addEventListener('pointerdown',e=>{
 if(!doc||e.button>1)return;const p=point(e),handle=e.target.closest('[data-handle]'),target=e.target.closest('#boxes [data-id]');
 if(space||e.button===1){gesture={kind:'pan',client:[e.clientX,e.clientY],start:view.slice(),scale:screenScale()};viewport.style.cursor='grabbing'}
 else if(tool==='line'){if(selected.size!==1)return;gesture={kind:'line',anchor:p};svg.append(svgEl('path',{id:'line-draft',d:`M${p.x},${p.y}L${p.x},${p.y}`}))}
 else if(tool!=='select'){gesture={kind:tool,anchor:p,before:snapshot()};$('draft').hidden=false;setDraft([p.x,p.y,p.x,p.y])}
 else if(handle){const r=row(handle.dataset.id);gesture={kind:'resize',r,corner:+handle.dataset.handle,original:r.bbox.slice(),before:snapshot(),client:[e.clientX,e.clientY]}}
 else if(target){const id=target.dataset.id;select(id,e.shiftKey,false);if(!e.shiftKey&&selected.size===1&&row(id).box_status!=='rejected')gesture={kind:'move',r:row(id),anchor:p,original:row(id).bbox.slice(),before:snapshot(),client:[e.clientX,e.clientY]}}
 else{selected.clear();refresh();gesture={kind:'pan',client:[e.clientX,e.clientY],start:view.slice(),scale:screenScale()}}
 svg.setPointerCapture(e.pointerId);e.preventDefault();
});
function setDraft(b){const r=$('draft');for(const [k,v]of Object.entries({x:b[0],y:b[1],width:b[2]-b[0],height:b[3]-b[1]}))r.setAttribute(k,v)}
svg.addEventListener('pointermove',e=>{
 if(!doc)return;const p=point(e);$('pointer-coordinates').textContent=`PDF 坐标 x ${p.x.toFixed(1)} · y ${p.y.toFixed(1)}`;
 const g=gesture;if(!g)return;
 if(g.kind==='line'){const c=doc.clip;g.end={x:Math.max(c[0],Math.min(c[2],p.x)),y:Math.max(c[1],Math.min(c[3],p.y))};$('line-draft').setAttribute('d',`M${g.anchor.x},${g.anchor.y}L${g.end.x},${g.end.y}`);return}
 if(g.kind==='pan'){setView([g.start[0]-(e.clientX-g.client[0])/g.scale,g.start[1]-(e.clientY-g.client[1])/g.scale,g.start[2],g.start[3]],false);return}
 if(g.kind==='draw'||g.kind==='scope'){g.box=clampedBox(normalized(g.anchor,p));setDraft(g.box);return}
 if(Math.hypot(e.clientX-g.client[0],e.clientY-g.client[1])<3&&!g.changed)return;
 let b=g.original.slice();if(g.kind==='move'){
  const dx=Math.max(doc.clip[0]-b[0],Math.min(doc.clip[2]-b[2],p.x-g.anchor.x)),dy=Math.max(doc.clip[1]-b[1],Math.min(doc.clip[3]-b[3],p.y-g.anchor.y));b=[b[0]+dx,b[1]+dy,b[2]+dx,b[3]+dy];
 }else{const i=g.corner,opposite=[{x:b[2],y:b[3]},{x:b[0],y:b[3]},{x:b[0],y:b[1]},{x:b[2],y:b[1]}][i];b=clampedBox(normalized(opposite,p))}
 if(b[2]-b[0]<.15||b[3]-b[1]<.15)return;g.r.bbox=b.map(v=>+v.toFixed(5));g.changed=true;paint();
});
async function endGesture(e,cancel=false){
 const g=gesture;gesture=null;viewport.style.cursor='';$('draft').hidden=true;if(!g)return;
 $('line-draft')?.remove();
 if(cancel){if(g.before){state.annotations=g.before.annotations;state.coverage=g.before.coverage;refresh()}return}
 if(g.kind==='line'){setTool('select');if(g.end&&Math.hypot(g.end.x-g.anchor.x,g.end.y-g.anchor.y)>.1)await leaderAction('manual',{points:[[g.anchor.x,g.anchor.y],[g.end.x,g.end.y]]});return}
 if(g.kind==='pan'){clearTimeout(imageTimer);imageTimer=setTimeout(renderDetail,100);return}
 if(g.kind==='scope'&&g.box&&g.box[2]-g.box[0]>5&&g.box[3]-g.box[1]>5){try{await save();const res=await post('/api/redetect',{clip:g.box});$('open-dialog').showModal();await watchJob(res.id)}catch(e){message(e.message,true)}setTool('select');return}
 if(g.kind==='draw'&&g.box&&g.box[2]-g.box[0]>.3&&g.box[3]-g.box[1]>.3){
  const id='M-'+(crypto.randomUUID?crypto.randomUUID():Date.now()+'-'+Math.random().toString(16).slice(2));
  state.annotations.push({id,bbox:g.box.map(v=>+v.toFixed(5)),text:'',category:'target',box_status:'pending',text_status:'pending',note:'',origin:'manual',updated_at:new Date().toISOString(),region_link:null});
  selected=new Set([id]);setTool('select');commit('add_box',g.before);$('label-text').focus();message('已补充一个框。可填写文字，再分别确认框和文字。');return;
 }
 if(g.changed){g.r.box_status='pending';g.r.text_status='pending';g.r.region_link=null;commit('adjust_box',g.before)}
}
svg.addEventListener('pointerup',e=>endGesture(e));svg.addEventListener('pointercancel',e=>endGesture(e,true));
viewport.addEventListener('wheel',e=>{if(!doc)return;e.preventDefault();zoom(Math.exp(Math.max(-100,Math.min(100,e.deltaY))*.002),point(e))},{passive:false});
async function renderImage(box,width,target,kind){
 const seq=kind==='detail'?++renderSeq:0;if(kind==='detail'){imageAbort?.abort();imageAbort=new AbortController();$('loading-image').hidden=false}
 try{const res=await fetch(url('/api/render',{bbox:JSON.stringify(box),width}),{signal:kind==='detail'?imageAbort.signal:undefined});if(!res.ok)throw Error('原图加载失败');
  const bounds=res.headers.get('X-PDF-Bounds').split(',').map(Number),blob=await res.blob();if(kind==='detail'&&seq!==renderSeq)return;
  const objectURL=URL.createObjectURL(blob);if(kind==='detail'){if(detailURL)URL.revokeObjectURL(detailURL);detailURL=objectURL}else{if(overviewURL)URL.revokeObjectURL(overviewURL);overviewURL=objectURL}
  target.setAttribute('href',objectURL);for(const [k,v]of Object.entries({x:bounds[0],y:bounds[1],width:bounds[2]-bounds[0],height:bounds[3]-bounds[1]}))target.setAttribute(k,v);target.setAttribute('preserveAspectRatio','none');
 }catch(e){if(e.name!=='AbortError')message(e.message,true)}finally{if(kind==='detail'&&seq===renderSeq)$('loading-image').hidden=true}
}
async function renderDetail(){if(!doc)return;const c=doc.clip;const box=[Math.max(c[0],view[0]),Math.max(c[1],view[1]),Math.min(c[2],view[0]+view[2]),Math.min(c[3],view[1]+view[3])];if(box[2]<=box[0]||box[3]<=box[1])return;await renderImage(box,Math.min(2400,viewport.clientWidth*devicePixelRatio),$('detail-image'),'detail')}
function next(){
 const items=filtered().filter(r=>r.box_status!=='rejected');if(!items.length){message('当前筛选已没有可核对项。可切换筛选或进入分格查漏。');return}
 const current=[...selected][0],i=items.findIndex(r=>r.id===current),target=items[(i+1)%items.length];select(target.id,false,true);
}
function confirmBoxes(both=false){
 const rows=rowsSelected().filter(r=>r.box_status!=='rejected');if(!rows.length)return;
 if(both&&(rows.length!==1||!rows[0].text.trim()||rows[0].text.includes('□'))){message('请先填写正确文字，去掉 □ 后再确认文字。',true);return}
 edit(both?'confirm_box_and_text':'confirm_box',()=>{for(const r of rows){r.box_status='confirmed';r.category='target';if(both)r.text_status='confirmed'}});
 message(`已确认 ${rows.length} 个目标框${both?'及其文字':''}。`);
}
function confirmText(){const rows=rowsSelected();if(rows.length!==1)return;const r=rows[0];if(!r.text.trim()||r.text.includes('□'))return message('请先填写文字，含 □ 的结果仍需核对。',true);edit('confirm_text',()=>r.text_status='confirmed')}
function mutateOne(action,fn){const rows=rowsSelected();if(rows.length===1)edit(action,()=>fn(rows[0]))}
$('label-text').addEventListener('change',e=>mutateOne('edit_text',r=>{r.text=e.target.value;r.text_status='pending'}));
$('label-note').addEventListener('change',e=>mutateOne('edit_note',r=>r.note=e.target.value));
$('label-category').addEventListener('change',e=>mutateOne('change_category',r=>{r.category=e.target.value;r.box_status='pending'}));
$('use-suggestion').onclick=()=>mutateOne('use_model_suggestion',r=>{r.text=base(r)?.suggestion||'';r.text_status='pending'});
for(const char of ['α','β','γ','δ','ε','ξ','π','μ','₁','₂','₃','₄','⁰','¹','²','³','⁴','₋','⁻']){
 const button=make('button',{'type':'button'},char);button.onclick=()=>{const input=$('label-text'),start=input.selectionStart??input.value.length,end=input.selectionEnd??start;const next=input.value.slice(0,start)+char+input.value.slice(end);mutateOne('insert_character',r=>{r.text=next;r.text_status='pending'});input.focus();input.setSelectionRange(start+char.length,start+char.length)};$('char-tools').append(button);
}
$('apply-box').onclick=()=>{const box=['x0','y0','x1','y1'].map(v=>+$('box-'+v).value),c=doc.clip;if(!box.every(Number.isFinite)||box[0]<c[0]||box[1]<c[1]||box[2]>c[2]||box[3]>c[3]||box[0]>=box[2]||box[1]>=box[3])return message('坐标必须位于检测范围内，右下坐标应大于左上坐标。',true);mutateOne('edit_box_coordinates',r=>{r.bbox=box;r.box_status='pending';r.text_status='pending';r.region_link=null})};
$('confirm-box').onclick=()=>confirmBoxes();$('confirm-text').onclick=confirmText;$('confirm-both').onclick=()=>confirmBoxes(true);
$('reject').onclick=()=>{if(!selected.size)return;edit('reject_boxes',()=>{for(const r of rowsSelected()){r.box_status='rejected';r.text_status='pending';r.region_link=null}});message('框已删除并保留记录，可以撤销或恢复。')};
$('restore').onclick=()=>{if(selected.size)edit('restore_boxes',()=>{for(const r of rowsSelected()){r.box_status='pending';r.text_status='pending'}})};
$('next-candidate').onclick=next;$('select-visible').onclick=()=>{const items=filtered();selected=new Set(items.map(r=>r.id));refresh();message(`已选择当前筛选中的 ${items.length} 项。批量操作只确认框，不会确认文字。`)};
$('filter').onchange=()=>{renderList();paint()};$('search').oninput=renderList;$('show-boxes').onchange=paint;$('show-aux').onchange=paint;
$('fit').onclick=fit;$('zoom-in').onclick=()=>zoom(.7);$('zoom-out').onclick=()=>zoom(1/.7);$('select-tool').onclick=()=>setTool('select');$('draw-tool').onclick=()=>setTool('draw');$('scope-tool').onclick=()=>setTool('scope');$('undo').onclick=()=>undo();$('redo').onclick=()=>undo(true);
function renderGridList(){const group=$('grid-list');group.replaceChildren();for(const c of doc.grid){const button=make('button',{'class':(state.coverage.includes(c.id)?'done ':'')+(gridId===c.id?'current':''),'data-cell':c.id},c.id+(state.coverage.includes(c.id)?' ✓':''));button.onclick=()=>focusGrid(c.id);group.append(button)}}
function focusGrid(id){gridId=id;const c=doc.grid.find(c=>c.id===id),b=c.bbox,w=b[2]-b[0],h=b[3]-b[1];setView([b[0]-w*.06,b[1]-h*.06,w*1.12,h*1.12]);renderGridList()}
function toggleGrid(v){gridMode=v;$('labels-panel').hidden=v;$('grid-panel').hidden=!v;$('labels-tab').classList.toggle('active',!v);$('grid-tab').classList.toggle('active',v);if(v&&!gridId)focusGrid(doc.grid.find(c=>!state.coverage.includes(c.id))?.id||doc.grid[0].id);paint()}
$('labels-tab').onclick=()=>toggleGrid(false);$('grid-tab').onclick=()=>toggleGrid(true);$('show-grid').onchange=paintGrid;
$('mark-grid').onclick=()=>{if(gridId&&!state.coverage.includes(gridId))edit('mark_grid_reviewed',()=>state.coverage.push(gridId))};$('unmark-grid').onclick=()=>{if(gridId)edit('unmark_grid',()=>state.coverage=state.coverage.filter(c=>c!==gridId))};$('next-grid').onclick=()=>{const i=doc.grid.findIndex(c=>c.id===gridId);focusGrid(doc.grid[(i+1)%doc.grid.length].id)};
async function post(path,body){const res=await fetch(url(path),{method:'POST',headers:{'Content-Type':'application/json','X-Review-Token':token},body:JSON.stringify(body)});const data=await res.json();if(!res.ok)throw Error(data.error||'请求失败');return data}
function download(data,name){const href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));const a=make('a',{href,download:name});a.click();setTimeout(()=>URL.revokeObjectURL(href),2000)}
$('backup').onclick=async()=>{try{await save();const res=await fetch(url('/api/export'));download(await res.json(),doc.name.replace(/\.pdf$/i,'')+'-核对备份.json')}catch(e){download({...snapshot(),revision:state.revision,unsaved_local_backup:true},'未保存-核对备份.json');message('已导出本页未保存修改的备份。'+e.message,true)}};
$('handoff').onclick=async()=>{try{await save();const res=await fetch(url('/api/handoff')),data=await res.json();download(data,doc.name.replace(/\.pdf$/i,'')+'-区域匹配输入.json');message(`已导出 ${data.labels.length} 个已确认目标框。仍有 ${data.unresolved_candidates} 个候选、${data.unreviewed_grid_cells} 格待核对。`)}catch(e){message('请先成功保存，再导出后续匹配数据。'+e.message,true)}};
$('import').onclick=()=>$('import-file').click();$('import-file').onchange=async e=>{const file=e.target.files[0];if(!file)return;try{
 const incoming=JSON.parse(await file.text());if(incoming.document_sha256!==doc.sha256||incoming.project_id!==doc.id)throw Error('备份属于其他 PDF、页面或检测范围，无法混用。');
 await save();const before=snapshot();const res=await post('/api/import',{state:incoming,revision:state.revision});const latest=await (await fetch(url('/api/state'))).json();state=latest;history.push(before);future=[];selected.clear();generation=0;savedGeneration=0;localStorage.removeItem(draftKey());refresh();showSave('已导入并保存 · 版本 '+res.revision);message('核对备份已导入，可以撤销此次导入。');
 }catch(err){message('导入失败：'+err.message,true)}finally{e.target.value=''}};
$('help').onclick=()=>$('help-dialog').showModal();
async function openDialog(){const data=await (await fetch('/api/projects')).json();projects=data.projects;token=data.token;$('project-select').replaceChildren(...projects.map(p=>make('option',{value:p.key},`${p.name} · 第 ${p.page} 页 · ${p.key}`)));if(project)$('project-select').value=project;$('open-dialog').showModal()}
$('open-regions').onclick=async()=>{try{await save();location.href='/regions.html?project='+encodeURIComponent(project)}catch(e){message(e.message,true)}};
$('open-project').onclick=openDialog;$('switch-project').onclick=async()=>{try{await save();location.href='/?project='+encodeURIComponent($('project-select').value)}catch(e){message(e.message,true)}};
async function watchJob(id){
 $('job-status').textContent='正在检测，时间取决于 PDF 大小；此时可以保留页面等待。';$('upload-pdf').disabled=true;
 try{for(;;){const r=await (await fetch('/api/jobs/'+encodeURIComponent(id))).json();$('job-status').textContent=r.message||'正在检测…';if(r.status==='complete'){location.href='/?project='+encodeURIComponent(r.project);return}if(r.status==='failed')throw Error(r.message);await new Promise(resolve=>setTimeout(resolve,1200))}}
 catch(e){$('job-status').textContent='检测失败：'+e.message;message('检测失败：'+e.message,true)}finally{$('upload-pdf').disabled=false}
}
$('upload-pdf').onclick=async()=>{const file=$('pdf-file').files[0];if(!file)return $('job-status').textContent='请先选择一个 PDF。';try{
 if(doc)await save();const page=+$('pdf-page').value;if(!Number.isInteger(page)||page<1)throw Error('页码应为正整数');
 $('upload-pdf').disabled=true;$('job-status').textContent='正在读取 PDF…';const res=await fetch('/api/upload?'+new URLSearchParams({name:file.name,page,scope:$('pdf-scope').value}),{method:'POST',headers:{'Content-Type':'application/pdf','X-Review-Token':token},body:file});const data=await res.json();if(!res.ok)throw Error(data.error);await watchJob(data.id);
 }catch(e){$('job-status').textContent=e.message;$('upload-pdf').disabled=false}};
window.addEventListener('keydown',e=>{
 const typing=['INPUT','TEXTAREA','SELECT'].includes(document.activeElement.tagName)||!!document.activeElement.closest('dialog');if(!doc)return;
 if(!typing&&(e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='z'){e.preventDefault();undo(e.shiftKey);return}if(typing)return;
 if(e.code==='Space'){e.preventDefault();space=true;viewport.style.cursor='grab'}
 if(e.key.toLowerCase()==='a')setTool('draw');if(e.key.toLowerCase()==='v')setTool('select');if(e.key.toLowerCase()==='n')next();if(e.key.toLowerCase()==='y')confirmBoxes();
 if(e.key.toLowerCase()==='l')lineTool();
 if((e.key==='Delete'||e.key==='Backspace')&&selected.size){e.preventDefault();$('reject').click()}
 if(e.key==='Escape'){if(gesture)endGesture(e,true);else{selected.clear();setTool('select');refresh()}}
});
window.addEventListener('keyup',e=>{if(e.code==='Space'){space=false;viewport.style.cursor=''}});window.addEventListener('blur',()=>{space=false;if(gesture)endGesture({},true)});
window.addEventListener('beforeunload',e=>{if(generation!==savedGeneration){e.preventDefault();e.returnValue=''}});window.addEventListener('resize',()=>{if(doc){paint();clearTimeout(imageTimer);imageTimer=setTimeout(renderDetail,300)}});
async function init(){
 try{
 const listing=await (await fetch('/api/projects')).json();token=listing.token;projects=listing.projects;$('open-regions').hidden=!(listing.features||[]).includes('region-associations');project=new URLSearchParams(location.search).get('project')||listing.default||projects[0]?.key;
 if(!project||!projects.some(p=>p.key===project)){showSave('请选择或检测一个 PDF');await openDialog();return}
 const res=await fetch(url('/api/project')),data=await res.json();if(!res.ok)throw Error(data.error);
 doc=data.document;$('workbench').classList.remove('busy');$('backup').disabled=false;$('handoff').disabled=false;baseline=data.baseline;byBase=new Map(baseline.map(r=>[r.id,r]));state=data.state;token=data.token;
 $('document-name').textContent=`${doc.name} · 第 ${doc.page} 页 · 原始结果 ${doc.summary.targets} 个字符串候选`;document.title=doc.name+' · 特殊字符串核对';
 const c=doc.clip;for(const [k,v]of Object.entries({x:c[0],y:c[1],width:c[2]-c[0],height:c[3]-c[1]}))$('scope-rect').setAttribute(k,v);
 try{const draft=JSON.parse(localStorage.getItem(draftKey())||'null');if(draft){
  if(draft.base_revision===state.revision){state.annotations=draft.data.annotations;state.coverage=draft.data.coverage;generation++;message('已恢复上次未完成保存的本机修改。');setTimeout(()=>queueSave('recover_local_draft'),600)}
  else if(JSON.stringify(draft.data.annotations)!==JSON.stringify(state.annotations)){
   message('发现较旧的未保存备份，已载入工程中的最新版本。可先下载旧备份，避免覆盖。',true);
   const b=make('button',{},'下载旧的未保存备份');b.onclick=()=>download(draft.data,'旧的未保存备份.json');$('message').append(b);
  }else localStorage.removeItem(draftKey());
 }}catch(e){}
 fit();refresh();showSave('已保存 · 版本 '+state.revision);const overviewPromise=renderImage(doc.clip,2200,$('overview'),'overview');await loadLeaders();const requested=new URLSearchParams(location.search).get('label');if(requested&&row(requested))select(requested,false,true);const requestedGrid=new URLSearchParams(location.search).get('grid');if(requestedGrid&&doc.grid.some(c=>c.id===requestedGrid)){toggleGrid(true);focusGrid(requestedGrid)}await overviewPromise;
 }catch(e){showSave('载入失败',true);message(e.message,true)}
}
init();
})();
