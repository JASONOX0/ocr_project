const os=require('os');
let playwright;try{playwright=require('playwright')}catch(e){playwright=require(process.env.PLAYWRIGHT_MODULE_PATH||os.homedir()+'/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright')}
const {chromium}=playwright;
const {spawn}=require('child_process'),fs=require('fs/promises');
const root=require('path').resolve(__dirname,'../..'),qa=root+'/tmp/review_edge_projects',base='http://127.0.0.1:8767',assert=(v,m)=>{if(!v)throw Error(m)};
(async()=>{
 await fs.mkdir(qa,{recursive:true});await fs.rm(qa+'/1',{recursive:true,force:true});await fs.cp(root+'/outputs/vector_review_projects/1',qa+'/1',{recursive:true});
 const server=spawn(process.env.REVIEW_PYTHON||os.homedir()+'/miniconda3/envs/ocr_project/bin/python',['-u','geology_review.py','serve','--root',qa,'--project','1','--port','8767'],{cwd:root,stdio:'ignore'});let browser;
 try{
 for(let i=0;i<50;i++){try{if((await fetch(base+'/api/projects')).ok)break}catch(e){}await new Promise(r=>setTimeout(r,100))}
 browser=await chromium.launch({headless:true,channel:'chrome'});const page=await browser.newPage({viewport:{width:1440,height:1000}});const errors=[];page.on('pageerror',e=>errors.push(e.message));await page.goto(base+'/?project=1');await page.waitForSelector('.candidate');
 const data=await (await fetch(base+'/api/project?project=1')).json();assert(data.state.revision===0,'Production copy not pristine');
 // Native renderer aligns to its actual pixel-grid bounds, including fractional PDF coordinates.
 const rendered=await fetch(base+'/api/render?'+new URLSearchParams({project:'1',bbox:JSON.stringify([800.03,400.07,820.11,420.17]),width:800}));const b=rendered.headers.get('x-pdf-bounds').split(',').map(Number);assert(b[0]<=800.03&&b[1]<=400.07&&b[2]>=820.11&&b[3]>=420.17,'Renderer returned incorrect pixel-grid bounds');
 let invalid=await fetch(base+'/api/render?'+new URLSearchParams({project:'1',bbox:'[0,0,9000,9000]',width:800}));assert(invalid.status===400,'Out-of-scope renderer accepted');
 // A failed save must preserve a recoverable draft and must not claim durable success.
 await page.route('**/api/save?*',route=>route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({error:'测试：临时保存不可用'})}));
 await page.locator('.candidate[data-id="S0100"]').click();await page.locator('#label-note').fill('未保存草稿恢复检查');await page.locator('#label-note').press('Tab');await page.waitForFunction(()=>document.getElementById('save-status').textContent.includes('未保存'));
 assert((await (await fetch(base+'/api/state?project=1')).json()).revision===0,'Failed save altered server state');await page.unroute('**/api/save?*');
 page.on('dialog',dialog=>dialog.accept());await page.reload();await page.waitForSelector('.candidate');await page.waitForFunction(()=>document.getElementById('save-status').textContent.startsWith('已保存 · 版本 1'));
 assert((await (await fetch(base+'/api/state?project=1')).json()).annotations.find(r=>r.id==='S0100').note==='未保存草稿恢复检查','Draft recovery lost edit');
 console.log('render bounds, rejected writes, draft recovery passed');
 // Wrong PDF imports are rejected before changing durable state.
 const bad={...data.state,document_sha256:'another-file'};const result=await fetch(base+'/api/import?project=1',{method:'POST',headers:{'Content-Type':'application/json','X-Review-Token':data.token},body:JSON.stringify({state:bad,revision:1})});assert(result.status===400,'Unrelated backup accepted');
 await page.locator('#fit').click();await page.locator('#scope-tool').click();const area=await page.locator('#map').boundingBox();await page.mouse.move(area.x+area.width*.35,area.y+area.height*.35);await page.mouse.down();await page.mouse.move(area.x+area.width*.60,area.y+area.height*.60,{steps:5});await page.mouse.up();await page.waitForURL(/project=map-/,{timeout:90000});await page.waitForSelector('#document-name');await page.waitForFunction(()=>document.getElementById('document-name').textContent.includes('字符串候选'));
 const project=new URL(page.url()).searchParams.get('project'),redetected=await (await fetch(base+'/api/project?project='+project)).json();assert(redetected.document.clip_method==='user_specified'&&redetected.document.name==='1.pdf','Range redetection metadata failed');assert(redetected.state.revision===0,'Range project inherited human edits');
 assert((await (await fetch(base+'/api/state?project=1')).json()).revision===1,'Range detection changed original review');
 console.log('range selection redetection passed',redetected.document.summary.targets,'labels');assert(errors.length===0,errors.join(';'));
 console.log('EDGE BROWSER QA PASSED');
 }finally{if(browser)await browser.close();server.kill('SIGTERM')}
})().catch(e=>{console.error(e);process.exit(1)});
