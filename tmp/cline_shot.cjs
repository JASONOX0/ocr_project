// Screenshot helper: node tmp/cline_shot.cjs <url> <out.png> [waitSelector] [stage]
const {chromium}=require('/Users/shiqichen/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
(async()=>{
  const [url,out,wait]=process.argv.slice(2);
  const browser=await chromium.launch({channel:'chrome',headless:true});
  const page=await browser.newPage({viewport:{width:1600,height:1000}});
  const errors=[];page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error')errors.push(m.text())});
  await page.goto(url);
  if(wait)await page.waitForSelector(wait,{timeout:60000}).catch(e=>errors.push('wait:'+e.message));
  await page.waitForTimeout(2500);
  await page.screenshot({path:out});
  console.log(JSON.stringify({errors,banner:await page.locator('#banner').textContent().catch(()=>null)}));
  await browser.close();
})();
