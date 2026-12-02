"""One-off: add region hover preview logic to studio.js (idempotent, asserts anchors)."""
from pathlib import Path

p = Path('/Users/shiqichen/Desktop/ocr_project/review_app/studio.js')
s = p.read_text()
if 'function setRegionHover' in s:
    print('already patched'); raise SystemExit


def rep(old, new, count=1):
    global s
    assert s.count(old) == count, (old[:80], s.count(old))
    s = s.replace(old, new)


# 1. Shared basis names + preview renderer + hover helpers, placed before regionDetails.
helpers = (
    "const BASIS={endpoint:'线尾在区域内',crossed:'末段经过',forward:'沿方向推测',near:'邻近推测',direct:'框下覆盖'};let hoverRegion=null;\n"
    "function drawRegionPreview(id,hovering){clear('region-preview');const rr=id&&links?.regions.find(r=>r.id===id);$('region-preview').classList.toggle('hovering',!!(rr&&hovering));"
    "$('region-preview-caption').textContent=rr?(hovering?'悬停预览（尚未选择）：':'当前选择：')+regionName(id):'';if(!rr)return;"
    "const b=rr.bbox,p=Math.max(b[2]-b[0],b[3]-b[1])*.07;$('region-preview').setAttribute('viewBox',[b[0]-p,b[1]-p,b[2]-b[0]+p*2,b[3]-b[1]+p*2].join(' '));"
    "$('region-preview').append(se('path',{d:rr.path,fill:rr.kind==='face'?'#cfe0f7':rr.color,stroke:rr.kind==='face'?'#174f9c':hovering?'#c9852c':'none','stroke-width':Math.max(b[2]-b[0],b[3]-b[1])*.01,'fill-rule':'evenodd'}))}\n"
    "function currentLink(){return regionRow()?.links[slot]||null}\n"
    "function paintRegionHover(){clear('region-hover');if(!hoverRegion)return;const rr=links?.regions.find(r=>r.id===hoverRegion);if(!rr)return;const s=scale();"
    "$('region-hover').append(se('path',{d:rr.path,fill:'#ffb020','fill-opacity':.32,'fill-rule':'evenodd',stroke:'#c9852c','stroke-width':2.5/s,'stroke-dasharray':(6/s)+' '+(3/s)}))}\n"
    "function regionTip(id){const rr=links.regions.find(r=>r.id===id),l=currentLink(),c=l?.candidates.find(c=>c.region_id===id),out=[node('strong',{},regionName(id))];"
    "out.push(node('small',{},c?'自动候选 · '+(BASIS[c.basis]||c.basis):'不在自动候选中，可人工点选'));if(l&&regionChoices[l.key]===id)out.push(node('small',{},'这是当前已选区域'));"
    "if(rr.kind==='face')out.push(node('small',{},'由边界线围成，推导得出，不是PDF原有对象'));if(rr.possibly_merged)out.push(node('small',{class:'warn'},'面积偏大，可能合并了多个地质单元'));"
    "if(rr.small_shape)out.push(node('small',{class:'warn'},'面积很小，可能是碎片或符号'));out.push(node('small',{},'单击选为'+(l?.line?'引导线 '+(slot+1):'框下区域参考')+'的对应区域'));return out}\n"
    "function setRegionHover(id,e){const tip=$('region-tip');if(!links||stage!=='regions'||!picking)id=null;if(id!==hoverRegion){hoverRegion=id;paintRegionHover();const l=currentLink(),chosen=l&&regionChoices[l.key];"
    "drawRegionPreview(id||chosen,!!id&&id!==chosen);if(id)tip.replaceChildren(...regionTip(id))}if(!id||!e){tip.hidden=true;return}"
    "const v=$('viewport').getBoundingClientRect();tip.hidden=false;let x=e.clientX-v.left+16,y=e.clientY-v.top+16;if(x+tip.offsetWidth>v.width-6)x=e.clientX-v.left-tip.offsetWidth-16;"
    "if(y+tip.offsetHeight>v.height-6)y=e.clientY-v.top-tip.offsetHeight-16;tip.style.left=Math.max(4,x)+'px';tip.style.top=Math.max(4,y)+'px'}\n"
)
rep("function regionDetails(){", helpers + "function regionDetails(){")

# 2. regionDetails: reuse the shared basis names and the preview renderer.
rep("{endpoint:'线尾在区域内',crossed:'末段经过',forward:'沿方向推测',near:'邻近推测',direct:'框下覆盖'}[l.candidates.find(c=>c.region_id===id).basis]",
    "BASIS[l.candidates.find(c=>c.region_id===id).basis]")
rep("function regionDetails(){const m=regionRow();clear('region-preview');if(!m){",
    "function regionDetails(){const m=regionRow();drawRegionPreview(null);if(!m){")
rep("const rr=links.regions.find(r=>r.id===chosen);if(rr){const b=rr.bbox,p=Math.max(b[2]-b[0],b[3]-b[1])*.07;$('region-preview').setAttribute('viewBox',[b[0]-p,b[1]-p,b[2]-b[0]+p*2,b[3]-b[1]+p*2].join(' '));$('region-preview').append(se('path',{d:rr.path,fill:rr.kind==='face'?'#cfe0f7':rr.color,stroke:rr.kind==='face'?'#174f9c':'none','stroke-width':Math.max(b[2]-b[0],b[3]-b[1])*.01,'fill-rule':'evenodd'}))}",
    "const hovering=picking&&hoverRegion&&hoverRegion!==chosen;drawRegionPreview(hovering?hoverRegion:chosen,hovering);")

# 3. paint(): drop the hover once picking ends (click, Esc, stage change); otherwise redraw at new zoom.
rep("if(tool==='line'&&manualPoints.length)$('draft-overlay')",
    "if(hoverRegion&&(!picking||stage!=='regions')){hoverRegion=null;clear('region-hover');$('region-tip').hidden=true;if(stage==='regions'&&regionRow())regionDetails()}else paintRegionHover();\n"
    "if(tool==='line'&&manualPoints.length)$('draft-overlay')")

# 4. Pointer tracking on the map while picking.
rep("$('canvas-position').textContent=p.map(v=>v.toFixed(1)).join(', ')+' 点';if(!gesture)return;",
    "$('canvas-position').textContent=p.map(v=>v.toFixed(1)).join(', ')+' 点';if(picking&&!gesture&&e.pointerType!=='touch')setRegionHover(e.target.closest('[data-region]')?.dataset.region||null,e);if(!gesture)return;")
rep("map.addEventListener('pointerout',()=>clearTimeout(hoverTimer));",
    "map.addEventListener('pointerout',()=>clearTimeout(hoverTimer));map.addEventListener('pointerleave',()=>setRegionHover(null));")

p.write_text(s)
print('patched')
