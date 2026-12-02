// node tmp/cline_flow.cjs <base> <project> <label> <stage> <out>
const {chromium}=require('/Users/shiqichen/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
(async()=>{
  const [base,project,label,stage,out]=process.argv.slice(2);
  const browser=await chromium.launch({channel:'chrome',headless:true});
  const page=await browser.newPage({viewport:{width:1600,height:1000}});
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(`${base}/studio.html?project=${project}&stage=${stage}&label=${label}`);
  await page.waitForFunction(()=>document.querySelectorAll('#label-list .row').length>0,{timeout:90000});
  if(stage==='regions')await page.waitForFunction(()=>document.querySelectorAll('#link-select option').length>0,{timeout:90000}).catch(e=>errors.push('links:'+e.message));
  if(stage==='leaders')await page.waitForFunction(()=>!document.getElementById('leader-summary').textContent.includes('正在'),{timeout:90000}).catch(()=>{});
  await page.locator('#focus-label').click().catch(()=>{});
  await page.waitForTimeout(2500);
  await page.screenshot({path:out});
  const right=await page.locator('.right').innerText();
  console.log(JSON.stringify({errors,right:right.slice(0,900)}));
  await browser.close();
})();
