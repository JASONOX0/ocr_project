// Symbol association stage: candidates for a dip-angle label, hover highlight, choose/confirm,
// map picking with tip, Esc, persistence after reload. Runs on a copy of project 1 only.
const fs=require('fs/promises'),{spawn}=require('child_process'),{chromium}=require('/Users/shiqichen/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const root='/Users/shiqichen/Desktop/ocr_project',qa=root+'/tmp/symbol_qa',base='http://127.0.0.1:8769',assert=(v,m)=>{if(!v)throw Error(m)},sleep=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
 const hard=setTimeout(()=>{console.error('HARD TIMEOUT');process.exit(3)},240000);
 const original=root+'/outputs/vector_review_projects/1',files=['review-state.json','linked-review/state.json','leaders/detection-baseline.json'],before=await Promise.all(files.map(f=>fs.readFile(original+'/'+f,'utf8')));
 // The live server may legitimately cache automatic results in original/symbols; the test must only leave it untouched.
 const symbolSnapshot=async()=>{const names=await fs.readdir(original+'/symbols').catch(()=>[]);return JSON.stringify(await Promise.all(names.sort().map(async n=>{const s=await fs.stat(original+'/symbols/'+n);return [n,s.size,s.mtimeMs]})))};
 const symbolsBefore=await symbolSnapshot(),hadReview=!!(await fs.stat(original+'/symbols/review-state.json').catch(()=>null));
 await fs.mkdir(qa,{recursive:true});await fs.rm(qa+'/1',{recursive:true,force:true});await fs.cp(original,qa+'/1',{recursive:true});await fs.rm(qa+'/1/symbols',{recursive:true,force:true});
 const srv=spawn('/Users/shiqichen/miniconda3/envs/ocr_project/bin/python',['-u','geology_review.py','serve','--root',qa,'--project','1','--port','8769'],{cwd:root,stdio:'ignore'});let b;
 try{
  let ready=false;for(let i=0;i<150;i++){try{if((await fetch(base+'/api/projects')).ok){ready=true;break}}catch{}await sleep(100)}assert(ready,'QA server unavailable');
  const t0=Date.now(),d=await(await fetch(base+'/api/symbols?project=1')).json();console.log('symbols payload',((Date.now()-t0)/1000).toFixed(1)+'s',JSON.stringify(d.diagnostics));
  const a1=d.matches.find(m=>m.label_id==='A0001');assert(a1&&a1.category==='auxiliary','A0001 missing');
  assert(a1.candidates[0]&&!a1.candidates[0].warnings.length&&a1.candidates[0].pdf_path_indices.join()==='35868,35869','A0001 dip symbol not top candidate: '+JSON.stringify(a1.candidates[0]?.pdf_path_indices));
  b=await chromium.launch({channel:'chrome',headless:true});const page=await b.newPage({viewport:{width:1510,height:1000}});page.setDefaultTimeout(30000);
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(base+'/studio.html?project=1&stage=symbols&label=A0001');
  await page.waitForFunction(()=>document.querySelectorAll('#symbol-candidates .candidate').length>0);
  assert(await page.locator('#stages [data-stage=symbols]').evaluate(n=>n.classList.contains('active')),'stage tab not active');
  assert(await page.locator('#symbol-overlay [data-symbol-mark]').count()>0,'candidate not drawn on map');
  const listText=await page.locator('#label-list').innerText();assert(listText.includes('A0001'),'auxiliary label not listed in symbol stage');
  console.log('OK list + overlay |',(await page.locator('#symbol-summary').innerText()));
  // Card hover highlights on map.
  await page.locator('#symbol-candidates .candidate').first().hover();await sleep(100);
  assert(await page.locator('#symbol-overlay g.hover').count()===1,'card hover did not highlight');
  // Choose + confirm.
  await page.locator('#symbol-candidates .candidate').first().getByText('选择此符号').click();
  await page.waitForFunction(()=>document.getElementById('save-status').textContent==='已保存符号关联');
  assert(await page.locator('#symbol-overlay g.chosen').count()===1,'chosen symbol not drawn');
  await page.locator('#confirm-symbol').click();await page.waitForFunction(()=>document.getElementById('symbol-summary').textContent.startsWith('人工确认：所选符号'));
  console.log('OK choose + confirm');
  // Map picking for another label: tip on hover, Esc cancels, click picks.
  await page.locator('#label-search').fill('A0002');await page.locator('#label-list [data-row=A0002]').click();
  await page.waitForFunction(()=>document.getElementById('selected-name').textContent.startsWith('A0002'));
  await page.locator('#pick-symbol').click();await sleep(150);
  const spot=await page.locator('#symbol-hit rect').evaluateAll(ns=>{for(const n of ns.reverse()){const r=n.getBoundingClientRect();if(r.width<4||r.height<4)continue;const x=r.left+r.width/2,y=r.top+r.height/2;if(document.elementFromPoint(x,y)?.closest('[data-symbol]')===n)return{id:n.dataset.symbol,x,y}}});
  assert(spot,'no pickable symbol on screen');
  await page.mouse.move(spot.x-2,spot.y);await page.mouse.move(spot.x,spot.y);await sleep(150);
  assert(await page.locator('#region-tip').isVisible(),'symbol tip hidden');const tip=await page.locator('#region-tip').innerText();assert(tip.includes(spot.id)&&tip.includes('A0002'),'tip text: '+tip);
  assert(await page.locator('#symbol-overlay g.hover').count()===1,'map hover highlight missing');
  await page.keyboard.press('Escape');await sleep(120);
  assert(await page.locator('#region-tip').isHidden()&&await page.locator('#symbol-hit rect').count()===0,'Esc did not end picking');
  console.log('OK pick hover + Esc |',tip.replace(/\n/g,' / '));
  await page.locator('#pick-symbol').click();await sleep(150);await page.mouse.move(spot.x-2,spot.y);await page.mouse.move(spot.x,spot.y);await page.mouse.click(spot.x,spot.y);
  await page.waitForFunction(id=>[...document.querySelectorAll('#symbol-candidates .candidate.chosen')].some(n=>n.dataset.symbolCard===id),spot.id);
  assert(await page.locator('#symbol-hit rect').count()===0,'picking stayed on after click');
  console.log('OK click picked',spot.id);
  // Reload restores state; filter "confirmed" shows A0001.
  await page.goto(base+'/studio.html?project=1&stage=symbols&label=A0001');await page.waitForFunction(()=>document.getElementById('symbol-summary').textContent.length>0&&!document.getElementById('symbol-summary').textContent.startsWith('正在'));
  assert((await page.locator('#symbol-summary').innerText()).startsWith('人工确认：所选符号'),'reload lost confirmation');
  const row=await page.locator('#label-list [data-row=A0001]').innerText();assert(row.includes('符号已确认'),'list status: '+row);
  await page.screenshot({path:qa+'/symbols.png'});
  // Evaluation includes the symbol line.
  await page.locator('details.more summary').click();await page.locator('#show-evaluation').click();await page.waitForFunction(()=>document.getElementById('evaluation-body').innerText.includes('符号关联'));
  const ev=await page.locator('#evaluation-body').innerText();assert(ev.includes('确认有符号 1'),'evaluation: '+ev.slice(0,300));
  console.log('OK reload + evaluation');
  const st=JSON.parse(await fs.readFile(qa+'/1/symbols/review-state.json','utf8'));assert(st.reviews.A0001.status==='confirmed'&&st.reviews.A0002.selected.length===1,'saved state wrong');
  assert(!errors.length,'page errors: '+errors.join('; '));
  const after=await Promise.all(files.map(f=>fs.readFile(original+'/'+f,'utf8')));assert(after.every((v,i)=>v===before[i]),'original project files changed');
  assert(await symbolSnapshot()===symbolsBefore,'original project symbols folder changed');
  assert(hadReview||!(await fs.stat(original+'/symbols/review-state.json').catch(()=>null)),'original project got symbol review records');
  console.log('PASS symbol association; original records unchanged');
 }finally{clearTimeout(hard);if(b)await b.close();srv.kill()}
})().catch(e=>{console.error(e);process.exit(1)});
