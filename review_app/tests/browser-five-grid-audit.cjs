const fs=require('fs/promises'),{spawn}=require('child_process');
const {chromium}=require('/Users/shiqichen/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const root='/Users/shiqichen/Desktop/ocr_project',qa=root+'/tmp/five_grid_audit_qa',base='http://127.0.0.1:8767';
const assert=(v,m)=>{if(!v)throw Error(m)},sleep=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
 const production=root+'/outputs/vector_review_projects/1',files=['review-state.json','linked-review/state.json'];
 const originals=await Promise.all(files.map(f=>fs.readFile(production+'/'+f,'utf8')));
 const initial=JSON.parse(originals[1]);
 assert(initial.grid_coverage.length===5,'Expected the five user-reviewed grids');
 await fs.mkdir(qa,{recursive:true});await fs.rm(qa+'/1',{recursive:true,force:true});await fs.cp(production,qa+'/1',{recursive:true});
 const srv=spawn('/Users/shiqichen/miniconda3/envs/ocr_project/bin/python',['-u','geology_review.py','serve','--root',qa,'--project','1','--port','8767'],{cwd:root,stdio:'ignore'});let browser;
 try{
  let ready=false;for(let i=0;i<150;i++){try{if((await fetch(base+'/api/projects')).ok){ready=true;break}}catch{}await sleep(100)}assert(ready,'QA server did not start');
  const data=await(await fetch(base+'/api/links?project=1')).json();
  const row=id=>data.rows.find(r=>r.label_id===id);
  assert(row('S0073').links.length===1&&row('S0073').links[0].key==='P15445-0','Neighbor line remains attached to S0073');
  assert(row('S0076').links.some(l=>l.key==='P15249-0'),'Neighbor S0076 lost its own line');
  assert(row('S0073').stale,'Changed line evidence did not request renewed review');
  let count=0;
  for(const id of ['S0029','S0049','S0002','S0031','S0047','S0059','S0062','S0082']){
   assert(!row(id).stale,id+' unchanged source evidence was marked stale');
   for(const l of row(id).links){
    if(initial.reviews[id].choices[l.key]===null){
     assert(l.suggested_region===null,id+' human unmatched choice overwritten');
     assert(l.automatic_region&&!l.ambiguous&&l.candidates[0].basis==='endpoint',id+' lacks a clear endpoint proposal');count++;
    }
   }
  }
  assert(count===11,'Expected 11 saved unmatched links, got '+count);
  browser=await chromium.launch({headless:true,channel:'chrome'});const p=await browser.newPage({viewport:{width:1580,height:1030}}),errors=[];
  p.on('pageerror',e=>errors.push(e.message));
  await p.goto(base+'/links.html?project=1&label=S0073');
  await p.waitForFunction(()=>document.getElementById('label').textContent.startsWith('S0073')&&document.getElementById('detail').getAttribute('href')&&document.getElementById('loading').hidden,null,{timeout:60000});
  assert(await p.locator('#slots button').count()===0,'Wrong extra line slot shown');
  assert((await p.locator('#summary').textContent()).includes('5 /'),'Five-grid progress lost');
  await p.screenshot({path:root+'/tmp/user-audit-five-cells/S0073-fixed-page.png',fullPage:true});
  await p.goto(base+'/links.html?project=1&label=S0029');await p.locator('#show-new-suggestion').waitFor({timeout:60000});
  const grid=await p.locator('#grid-select').inputValue(),view=await p.locator('#map').getAttribute('viewBox');
  await p.locator('#show-new-suggestion').click();await p.waitForFunction(()=>document.getElementById('saved').textContent==='已保存');
  assert(await p.locator('#active-regions path').count()===1,'New fill not visible');
  assert(await p.locator('#selection-preview path').count()>=4,'Triple preview missing');
  assert(await p.locator('#map').getAttribute('viewBox')===view,'Suggestion jumped the grid view');
  await p.reload();await p.waitForFunction(()=>document.getElementById('label').textContent.startsWith('S0029'),null,{timeout:60000});
  assert(await p.locator('#grid-select').inputValue()===grid,'Grid changed');
  assert(await p.locator('input[value="region_missing"]').isChecked(),'User issue was cleared');
  assert(await p.locator('#active-regions path').count()===1,'Choice not restored');
  const saved=JSON.parse(await fs.readFile(qa+'/1/linked-review/state.json','utf8'));
  assert(JSON.stringify(saved.grid_coverage)===JSON.stringify(initial.grid_coverage),'Coverage changed');
  assert(saved.reviews.S0029.choices['P15395-0']===row('S0029').links[0].automatic_region,'New choice not saved');
  assert(saved.reviews.S0029.note===initial.reviews.S0029.note,'Original note lost');
  for(const [id,r]of Object.entries(initial.reviews))if(id!=='S0029')assert(JSON.stringify(saved.reviews[id])===JSON.stringify(r),id+' unrelated review changed');
  await p.screenshot({path:root+'/tmp/user-audit-five-cells/S0029-new-suggestion-page.png',fullPage:true});
  await p.setViewportSize({width:390,height:844});assert(!await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth),'Mobile overflow');
  for(let i=0;i<files.length;i++)assert(await fs.readFile(production+'/'+files[i],'utf8')===originals[i],'Production annotations changed');
  assert(await fs.readFile(qa+'/1/review-state.json','utf8')===originals[0],'Source boxes changed');
  assert(!errors.length,errors.join(';'));
  console.log('PASS: five saved grids and nine reports retained; S0073/S0076 ownership; 11 clear endpoint proposals; human null retained until explicit click; suggestion save/reload; notes/issues preserved; unchanged grid view; mobile layout; production/source annotations untouched');
 }finally{if(browser)await browser.close();srv.kill('SIGTERM')}
})().catch(e=>{console.error(e);process.exitCode=1});
