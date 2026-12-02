const fs=require('fs/promises'),path=require('path'),{chromium}=require('/Users/shiqichen/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const root='/Users/shiqichen/Desktop/ocr_project',out=root+'/tmp/group_meeting_20261109/assets',base='http://127.0.0.1:8766';
(async()=>{const browser=await chromium.launch({headless:true,channel:'chrome'});try{
 const page=await browser.newPage({viewport:{width:1700,height:1400},deviceScaleFactor:1});
 for(const name of ['split-fills','split-strokes','color-local','isolated-region']){
  await page.goto('file://'+out+'/'+name+'.svg');await page.locator('svg').screenshot({path:out+'/'+name+'.png',omitBackground:false});
 }
 async function inspect(label,name,{boxes=true,leaders=true,zoomOut=0,before=false}={}){
  const p=await browser.newPage({viewport:{width:1750,height:950},deviceScaleFactor:1});
  if(before){const old=JSON.parse(await fs.readFile(root+'/tmp/leaders-before-width-optimization.json','utf8'));await p.route('**/api/leaders?*',route=>route.fulfill({contentType:'application/json',body:JSON.stringify(old)}));}
  await p.goto(base+'/?project=1&label='+label);await p.waitForFunction(label=>document.getElementById('selected-title').textContent===label&&+document.getElementById('detail-image').getAttribute('width')<120&&document.getElementById('loading-image').hidden,label);
  if(!boxes)await p.locator('#show-boxes').uncheck();if(!leaders)await p.locator('#show-leaders').uncheck();for(let i=0;i<zoomOut;i++)await p.locator('#zoom-out').click();
  if(zoomOut){await p.waitForTimeout(450);await p.waitForFunction(()=>document.getElementById('loading-image').hidden);}
  await p.addStyleTag({content:'#map-hint{display:none}'});await p.locator('#map').screenshot({path:out+'/'+name+'.png'});await p.close();
 }
 await inspect('S0103','review-boxes',{leaders:false,zoomOut:2});
 await inspect('S0100','leader-method');
 await inspect('S0066','S0066-before',{before:true});
 await inspect('S0066','S0066-after');
 console.log('Captured PDF layers and live review examples without saving changes');
}finally{await browser.close()}})().catch(e=>{console.error(e);process.exit(1)});
