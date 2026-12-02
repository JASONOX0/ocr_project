const os=require('os');
let playwright;try{playwright=require('playwright')}catch(e){playwright=require(process.env.PLAYWRIGHT_MODULE_PATH||os.homedir()+'/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright')}
const {chromium}=playwright;
const {spawn}=require('child_process'),fs=require('fs/promises'),path=require('path');
const root=require('path').resolve(__dirname,'../..'),qa=root+'/tmp/review_qa_projects',base='http://127.0.0.1:8766';
const assert=(c,m)=>{if(!c)throw Error(m)};
(async()=>{
 await fs.mkdir(qa,{recursive:true});await fs.rm(qa+'/1',{recursive:true,force:true});await fs.cp(root+'/outputs/vector_review_projects/1',qa+'/1',{recursive:true});
 const server=spawn(process.env.REVIEW_PYTHON||os.homedir()+'/miniconda3/envs/ocr_project/bin/python',['-u','geology_review.py','serve','--root',qa,'--project','1','--port','8766'],{cwd:root});let logs='';server.stderr.on('data',d=>logs+=d);
 let browser;
 try{
 for(let i=0;i<100;i++){try{if((await fetch(base+'/api/projects')).ok)break}catch(e){}await new Promise(r=>setTimeout(r,100))}
 browser=await chromium.launch({headless:true,channel:'chrome'});const page=await browser.newPage({viewport:{width:1600,height:1000},acceptDownloads:true});const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(base+'/?project=1');await page.waitForSelector('.candidate');await page.waitForFunction(()=>document.getElementById('overview').getAttribute('href')?.startsWith('blob:'));
 await page.screenshot({path:root+'/tmp/pdfs/review-workbench-overview.png',fullPage:true});
 const getState=async()=>await (await fetch(base+'/api/state?project=1')).json();
 const waitSave=async()=>{await page.waitForFunction(()=>document.getElementById('save-status').textContent.startsWith('已保存'));await page.waitForTimeout(100)};
 console.log('loaded candidates',await page.locator('.candidate').count());
 await page.locator('.candidate[data-id="S0100"]').click();await page.waitForFunction(()=>document.getElementById('crop-image').complete&&document.getElementById('crop-image').naturalWidth>0);
 await page.locator('#label-text').fill('πγδPt₃²');await page.locator('#label-text').press('Tab');
 await page.locator('#confirm-both').click();await waitSave();let state=await getState();let r=state.annotations.find(r=>r.id==='S0100');assert(r.box_status==='confirmed'&&r.text_status==='confirmed'&&r.text==='πγδPt₃²','Confirm both failed');
 console.log('confirmed and saved',r.id,state.revision);
 await page.screenshot({path:root+'/tmp/pdfs/review-workbench-edit.png',fullPage:true});
 await page.locator('#reject').click();await waitSave();assert((await getState()).annotations.find(r=>r.id==='S0100').box_status==='rejected','Deletion not persisted');
 await page.locator('#undo').click();await waitSave();assert((await getState()).annotations.find(r=>r.id==='S0100').box_status==='confirmed','Undo deletion failed');
 await page.locator('#redo').click();await waitSave();assert((await getState()).annotations.find(r=>r.id==='S0100').box_status==='rejected','Redo failed');
 await page.locator('#restore').click();await waitSave();
 await page.locator('summary').filter({hasText:'精确调整框坐标'}).click();const original=+(await page.locator('#box-x0').inputValue());await page.locator('#box-x0').fill(String(original+.1));await page.locator('#apply-box').click();await waitSave();r=(await getState()).annotations.find(r=>r.id==='S0100');assert(Math.abs(r.bbox[0]-original-.1)<.0001&&r.box_status==='pending'&&r.text_status==='pending','Box edit did not invalidate confirmation');
 const beforeMove=r.bbox.slice();let box=await page.locator('#boxes g[data-id="S0100"] rect').boundingBox();await page.mouse.move(box.x+box.width/2,box.y+box.height/2);await page.mouse.down();await page.mouse.move(box.x+box.width/2+12,box.y+box.height/2+8,{steps:5});await page.mouse.up();await waitSave();r=(await getState()).annotations.find(r=>r.id==='S0100');assert(r.bbox[0]>beforeMove[0]&&r.bbox[1]>beforeMove[1],'Dragging failed');
 const beforeResize=r.bbox.slice();let handle=await page.locator('#handles rect').nth(2).boundingBox();await page.mouse.move(handle.x+handle.width/2,handle.y+handle.height/2);await page.mouse.down();await page.mouse.move(handle.x+handle.width/2+10,handle.y+handle.height/2+10,{steps:5});await page.mouse.up();await waitSave();r=(await getState()).annotations.find(r=>r.id==='S0100');assert(r.bbox[2]>beforeResize[2]&&r.bbox[3]>beforeResize[3],'Resize failed');
 console.log('delete restore undo redo move resize passed');
 await page.locator('#draw-tool').click();const area=await page.locator('#map').boundingBox();await page.mouse.move(area.x+area.width*.65,area.y+area.height*.55);await page.mouse.down();await page.mouse.move(area.x+area.width*.78,area.y+area.height*.61,{steps:5});await page.mouse.up();
 await page.locator('#label-text').fill('αβ₁');await page.locator('#label-text').press('Tab');await page.locator('#confirm-both').click();await waitSave();state=await getState();const added=state.annotations.find(r=>r.id.startsWith('M-'));assert(added&&added.box_status==='confirmed'&&added.text==='αβ₁','Manual addition failed');
 console.log('manual added',added.id);
 await page.locator('#grid-tab').click();await page.locator('[data-cell="R2C2"]').click();await page.locator('#mark-grid').click();await waitSave();assert((await getState()).coverage.includes('R2C2'),'Grid coverage not saved');
 await page.reload();await page.waitForSelector('.candidate');assert((await page.locator('#count-coverage').textContent()).includes('1 / 30'),'Reload lost coverage');
 await page.locator('#filter').selectOption('all');await page.locator('#search').fill('αβ₁');await page.locator('.candidate').click();assert(await page.locator('#label-text').inputValue()==='αβ₁','Reload lost manual correction');
 const downloadWait=page.waitForEvent('download');await page.locator('#handoff').click();const download=await downloadWait;const exported=JSON.parse(await fs.readFile(await download.path(),'utf8'));assert(exported.labels.some(l=>l.id===added.id&&l.text_confirmed),'Handoff lost confirmed manual label');assert(!exported.review_complete,'Handoff falsely claims completion');
 const backupWait=page.waitForEvent('download');await page.locator('#backup').click();const backup=await backupWait;const backupPath=await backup.path();
 await page.locator('#import-file').setInputFiles(backupPath);await page.waitForFunction(()=>document.getElementById('save-status').textContent.startsWith('已导入并保存'));
 console.log('disk reload export and import passed');
 await page.locator('#search').fill('');await page.locator('#filter').selectOption('low');const lowCount=await page.locator('.candidate').count();await page.locator('#select-visible').click();await page.locator('#confirm-box').click();await waitSave();state=await getState();assert(state.annotations.filter(r=>r.box_status==='confirmed').length>=lowCount,'Batch confirm failed');
 console.log('batch confirmed',lowCount);
 const projects=await (await fetch(base+'/api/projects')).json();let denied=await fetch(base+'/api/save?project=1',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});assert(denied.status===403,'Unauthenticated write accepted');
 let stale=await fetch(base+'/api/save?project=1',{method:'POST',headers:{'Content-Type':'application/json','X-Review-Token':projects.token},body:JSON.stringify({state,revision:0})});assert(stale.status===409,'Stale write accepted');
 await page.setViewportSize({width:390,height:844});await page.screenshot({path:root+'/tmp/pdfs/review-workbench-mobile.png',fullPage:true});assert(!await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),'Mobile horizontal overflow');
 await page.setViewportSize({width:1600,height:1000});await page.locator('#open-project').click();await page.locator('#pdf-file').setInputFiles(root+'/1.pdf');await page.locator('#upload-pdf').click();await page.waitForURL(/project=map-/, {timeout:90000});await page.waitForSelector('.candidate',{timeout:30000});const title=await page.locator('#document-name').textContent();assert(title.startsWith('1.pdf'),'Upload lost display name');assert(await page.locator('#count-confirmed').textContent()==='0','New detection inherited confirmations');
 console.log('upload redetection passed',title);assert(errors.length===0,'Page errors: '+errors.join(';'));console.log('BROWSER QA PASSED');
 }finally{if(browser)await browser.close();server.kill('SIGTERM');console.log('Server trace tail:',logs.slice(-500))}
})().catch(e=>{console.error(e);process.exit(1)});
