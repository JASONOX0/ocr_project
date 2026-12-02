// Region picker hover preview: hovering a region while picking highlights it, shows a tip and a
// side preview, but writes nothing; leaving / Esc / clicking clears it. Runs on a copy of project 1.
const fs=require('fs/promises'),{spawn}=require('child_process'),{chromium}=require('/Users/shiqichen/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const root='/Users/shiqichen/Desktop/ocr_project',qa=root+'/tmp/region_hover_qa',base='http://127.0.0.1:8768',assert=(v,m)=>{if(!v)throw Error(m)},sleep=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
 const original=root+'/outputs/vector_review_projects/1',files=['review-state.json','linked-review/state.json'],before=await Promise.all(files.map(f=>fs.readFile(original+'/'+f,'utf8')));
 await fs.mkdir(qa,{recursive:true});await fs.rm(qa+'/1',{recursive:true,force:true});await fs.cp(original,qa+'/1',{recursive:true});
 const srv=spawn('/Users/shiqichen/miniconda3/envs/ocr_project/bin/python',['-u','geology_review.py','serve','--root',qa,'--project','1','--port','8768'],{cwd:root,stdio:'ignore'});let b;
 try{
  let ready=false;for(let i=0;i<150;i++){try{if((await fetch(base+'/api/projects')).ok){ready=true;break}}catch{}await sleep(100)}assert(ready,'QA server unavailable');
  const d=await(await fetch(base+'/api/links?project=1')).json();
  const target=d.rows.find(r=>r.links.length&&r.links[0].candidates.length);assert(target,'no row with region candidates');
  b=await chromium.launch({channel:'chrome',headless:true});const page=await b.newPage({viewport:{width:1510,height:1000}});page.setDefaultTimeout(60000);
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(base+'/studio.html?project=1&stage=regions&label='+target.label_id);
  await page.waitForFunction(()=>document.querySelectorAll('#link-select option').length>0&&document.querySelectorAll('#region-hit path').length>0);
  const chosenBefore=await page.locator('#region-select').inputValue();
  const linkedBefore=await fs.readFile(qa+'/1/linked-review/state.json','utf8');
  // Without picking, hovering the map must not preview regions.
  await page.locator('#fit').click();await sleep(300);await page.locator('#pick-region').click();
  const spot=await page.locator('#region-hit path').evaluateAll((ns,chosen)=>{const vp=document.getElementById('viewport').getBoundingClientRect();
   for(const n of ns){if(n.dataset.region===chosen)continue;const b=n.getBBox();if(b.width*b.height<40)continue;const p=new DOMPoint(b.x+b.width/2,b.y+b.height/2);if(!n.isPointInFill(p))continue;
    const s=p.matrixTransform(n.getScreenCTM());if(s.x<vp.left+20||s.x>vp.right-20||s.y<vp.top+20||s.y>vp.bottom-20)continue;
    const hit=document.elementFromPoint(s.x,s.y)?.closest('[data-region]');if(hit?.dataset.region===n.dataset.region)return{id:n.dataset.region,x:s.x,y:s.y}}},chosenBefore);
  assert(spot,'no hoverable region found on screen');
  await page.keyboard.press('Escape');await sleep(100);await page.mouse.move(spot.x,spot.y);await sleep(150);
  assert(await page.locator('#region-hover path').count()===0,'hover preview shown while not picking');
  // Picking: hover previews, tip and side preview.
  await page.locator('#pick-region').click();await page.mouse.move(spot.x-3,spot.y-3);await page.mouse.move(spot.x,spot.y);await sleep(150);
  assert(await page.locator('#region-hover path').count()===1,'hover highlight missing');
  assert(await page.locator('#region-tip').isVisible(),'tip hidden');
  const tip=await page.locator('#region-tip').innerText();assert(tip.includes(spot.id)&&tip.includes('单击选为'),'tip text wrong: '+tip);
  const cap=await page.locator('#region-preview-caption').innerText();assert(cap.startsWith('悬停预览')&&cap.includes(spot.id),'caption wrong: '+cap);
  assert(await page.locator('#region-preview').evaluate(n=>n.classList.contains('hovering')),'side preview not in hover style');
  assert(await page.locator('#region-select').inputValue()===chosenBefore,'hover changed the selection');
  await sleep(800);assert(await fs.readFile(qa+'/1/linked-review/state.json','utf8')===linkedBefore,'hover wrote review state');
  console.log('OK hover',spot.id,'|',tip.replace(/\n/g,' / '));
  // Leaving the map clears the hover and restores the chosen preview.
  await page.mouse.move(5,5);await sleep(150);
  assert(await page.locator('#region-hover path').count()===0&&await page.locator('#region-tip').isHidden(),'hover not cleared on leave');
  const cap2=await page.locator('#region-preview-caption').innerText();assert(chosenBefore?cap2.startsWith('当前选择'):cap2==='','caption not restored: '+cap2);
  console.log('OK leave cleared');
  // Esc cancels picking and clears.
  await page.mouse.move(spot.x,spot.y);await sleep(120);assert(await page.locator('#region-hover path').count()===1,'re-hover failed');
  await page.keyboard.press('Escape');await sleep(120);
  assert(await page.locator('#region-hover path').count()===0&&await page.locator('#region-tip').isHidden(),'Esc did not clear hover');
  console.log('OK escape cleared');
  // Click selects the hovered region (draft only), then the hover disappears.
  await page.locator('#pick-region').click();await page.mouse.move(spot.x-2,spot.y);await page.mouse.move(spot.x,spot.y);await sleep(120);
  await page.mouse.click(spot.x,spot.y);await page.waitForFunction(id=>document.getElementById('region-select').value===id,spot.id);
  assert(await page.locator('#region-hover path').count()===0&&await page.locator('#region-tip').isHidden(),'hover remained after click');
  const cap3=await page.locator('#region-preview-caption').innerText();assert(cap3.startsWith('当前选择')&&cap3.includes(spot.id),'caption after click: '+cap3);
  console.log('OK click selects',spot.id);
  await page.screenshot({path:qa+'/region-hover.png'});
  assert(!errors.length,'page errors: '+errors.join('; '));
  const after=await Promise.all(files.map(f=>fs.readFile(original+'/'+f,'utf8')));assert(after.every((v,i)=>v===before[i]),'original human records changed');
  console.log('OK region hover preview; original records unchanged');
 }finally{if(b)await b.close();srv.kill()}
})().catch(e=>{console.error(e);process.exit(1)});
