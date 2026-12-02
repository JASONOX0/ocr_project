const fs=require('fs/promises'),{spawn}=require('child_process'),{chromium}=require('/Users/shiqichen/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const root='/Users/shiqichen/Desktop/ocr_project',qa=root+'/tmp/hover_review_qa',base='http://127.0.0.1:8767',assert=(v,m)=>{if(!v)throw Error(m)},sleep=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
 const original=root+'/outputs/vector_review_projects/1',files=['review-state.json','linked-review/state.json'],before=await Promise.all(files.map(f=>fs.readFile(original+'/'+f,'utf8'))),state=JSON.parse(before[1]);
 await fs.mkdir(qa,{recursive:true});await fs.rm(qa+'/1',{recursive:true,force:true});await fs.cp(original,qa+'/1',{recursive:true});
 const srv=spawn('/Users/shiqichen/miniconda3/envs/ocr_project/bin/python',['-u','geology_review.py','serve','--root',qa,'--project','1','--port','8767'],{cwd:root,stdio:'ignore'});let b;
 try{
  let ready=false;for(let i=0;i<150;i++){try{if((await fetch(base+'/api/projects')).ok){ready=true;break}}catch{}await sleep(100)}assert(ready,'QA server unavailable');
  const d=await(await fetch(base+'/api/links?project=1')).json(),row=id=>d.rows.find(r=>r.label_id===id);
  assert(row('S0037').links[0].suggested_region==='F00070-001','Boundary-gap proposal missing');
  assert(row('S0037').links[0].candidates[0].boundary_gap,'Boundary evidence absent');
  assert(row('S0100').links.length===2&&row('S0100').links.some(l=>l.key==='P15284-0'),'Tiny leader missing');
  assert(row('S0002').links.every(l=>l.suggested_region&&l.updated_proposal),'New suggestions not applied directly');
  assert(await fs.readFile(qa+'/1/linked-review/state.json','utf8')===before[1],'Reading rewrote user history');
  b=await chromium.launch({headless:true,channel:'chrome'});const p=await b.newPage({viewport:{width:1580,height:1030}}),errors=[];p.on('pageerror',e=>errors.push(e.message));
  await p.goto(base+'/links.html?project=1&label=S0037');await p.waitForFunction(()=>document.getElementById('label').textContent.startsWith('S0037')&&document.getElementById('detail').getAttribute('href')&&document.getElementById('loading').hidden,null,{timeout:60000});
  assert(await p.locator('#active-regions path').count()===1,'Default region invisible');assert(await p.locator('#guides line').count()===1,'Inferred gap not distinguished');
  const view=await p.locator('#map').getAttribute('viewBox'),grid=await p.locator('#grid-select').inputValue();
  const ids=await p.locator('#all-boxes g').evaluateAll(gs=>gs.map(g=>g.dataset.label).filter(id=>id!=='S0037'));
  assert(ids.length>1,'No frame to hover');const target=ids[0];
  await p.locator('#all-boxes g[data-label="'+target+'"] .hit').hover();await p.waitForFunction(id=>document.getElementById('label').textContent.startsWith(id),target);
  assert(await p.locator('#selection-preview path').count()>0,'Hover preview empty');assert(await p.locator('#map').getAttribute('viewBox')===view,'Hover changed viewport');
  await p.mouse.move(1400,200);assert((await p.locator('#label').textContent()).startsWith(target),'Preview did not persist for side-panel use');
  assert(await fs.readFile(qa+'/1/linked-review/state.json','utf8')===before[1],'Hover saved unintended changes');
  await p.locator('#problem').click();await p.locator('input[value="uncertain"]').check();await p.locator('#note').fill('悬停切换也保留这条备注');
  await p.locator('#all-boxes g[data-label="S0037"] .hit').hover();await p.waitForFunction(()=>document.getElementById('label').textContent.startsWith('S0037'));
  let s=JSON.parse(await fs.readFile(qa+'/1/linked-review/state.json','utf8'));assert(s.reviews[target].note==='悬停切换也保留这条备注','Dirty note lost during hover');assert(JSON.stringify(s.grid_coverage)===JSON.stringify(state.grid_coverage),'Grid progress changed');
  await p.screenshot({path:root+'/tmp/pdfs/hover-review-S0037.png',fullPage:true});
  await p.goto(base+'/links.html?project=1&label=S0155');await p.locator('#fix-box').waitFor();assert((await p.locator('#fix-box').getAttribute('href')).includes('label=S0155'),'Box correction link invalid');
  await p.goto(base+'/links.html?project=1&label=S0100');await p.waitForFunction(()=>document.getElementById('label').textContent.startsWith('S0100')&&document.getElementById('detail').getAttribute('href')&&document.getElementById('loading').hidden);assert(await p.locator('#slots button').count()===2,'Two leader slots missing');
  await p.screenshot({path:root+'/tmp/pdfs/hover-review-S0100.png',fullPage:true});
  for(let i=0;i<files.length;i++)assert(await fs.readFile(original+'/'+files[i],'utf8')===before[i],'Production annotations changed');
  assert(!errors.length,errors.join(';'));console.log('PASS: hover selects full relation without click or view jump; preview persists; no hover writes; edited note preserved; new suggestions visible; short leader and boundary-gap fixes; box correction entry; production state untouched');
 }finally{if(b)await b.close();srv.kill('SIGTERM')}
})().catch(e=>{console.error(e);process.exitCode=1});
