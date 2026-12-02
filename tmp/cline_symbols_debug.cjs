// Debug: step timing for the symbol stage (copy of project 1, port 8769).
const fs=require('fs/promises'),{spawn}=require('child_process'),{chromium}=require('/Users/shiqichen/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const root='/Users/shiqichen/Desktop/ocr_project',qa=root+'/tmp/symbol_qa',base='http://127.0.0.1:8769',sleep=ms=>new Promise(r=>setTimeout(r,ms)),t0=Date.now(),log=(...a)=>console.log(((Date.now()-t0)/1000).toFixed(1),...a);
(async()=>{
 const srv=spawn('/Users/shiqichen/miniconda3/envs/ocr_project/bin/python',['-u','geology_review.py','serve','--root',qa,'--project','1','--port','8769'],{cwd:root,stdio:'ignore'});let b;
 const kill=setTimeout(()=>{log('HARD TIMEOUT');srv.kill();process.exit(2)},90000);
 try{
  for(let i=0;i<150;i++){try{if((await fetch(base+'/api/projects')).ok)break}catch{}await sleep(100)}log('server up');
  b=await chromium.launch({channel:'chrome',headless:true});const page=await b.newPage({viewport:{width:1510,height:1000}});page.setDefaultTimeout(20000);
  page.on('pageerror',e=>log('PAGEERROR',e.message));page.on('console',m=>log('console',m.text()));page.on('requestfinished',r=>log('req',r.url().replace(base,'')));
  await page.goto(base+'/studio.html?project=1&stage=symbols&label=A0001');log('goto done');
  for(let i=0;i<10;i++){await sleep(1500);const s=await Promise.race([page.evaluate(()=>({cards:document.querySelectorAll('#symbol-candidates .candidate').length,summary:document.getElementById('symbol-summary').textContent,status:document.getElementById('render-status').textContent,banner:document.getElementById('banner').textContent,stage:document.querySelector('#stages .active')?.dataset.stage,sel:document.getElementById('selected-name').textContent})),sleep(5000).then(()=>'EVAL TIMEOUT (main thread blocked)')]);log(JSON.stringify(s));if(s.cards)break}
 }catch(e){log('ERR',e.message)}finally{clearTimeout(kill);if(b)await b.close();srv.kill()}
})();
