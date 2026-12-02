const {chromium}=require('/Users/shiqichen/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
(async()=>{
 const browser=await chromium.launch({headless:true,channel:'chrome'});
 const page=await browser.newPage({viewport:{width:1440,height:1000}});
 const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto('file:///Users/shiqichen/Desktop/ocr_project/output/color-region-viewer/1-color-regions.html');
 await page.screenshot({path:'/Users/shiqichen/Desktop/ocr_project/tmp/pdfs/color-viewer.png',fullPage:true});
 console.log('paths',await page.locator('.region').count());
 let hit=null;
 const bounds=await page.locator('#map').boundingBox();
 for(let y=bounds.y+50;y<bounds.y+bounds.height-40&&!hit;y+=30){
  for(let x=bounds.x+80;x<bounds.x+bounds.width-50;x+=40){
   const id=await page.evaluate(({x,y})=>document.elementFromPoint(x,y)?.closest('.region')?.id,{x,y});if(id){hit={x,y,id};break}
  }
 }
 if(!hit)throw Error('No visible selectable region');
 await page.mouse.move(hit.x,hit.y);if(!(await page.locator('#map').getAttribute('class')||'').includes('has-selection'))throw Error('Hover failed');
 console.log('hover',await page.locator('#name').textContent(),await page.locator('#hex').textContent());
 await page.mouse.click(hit.x,hit.y);await page.mouse.move(20,20);if(!(await page.locator('#state').textContent()).startsWith('已固定'))throw Error('Pin failed');
 await page.locator('#isolate').check();console.log('isolation opacity',await page.locator('.region:not(.active)').first().evaluate(el=>getComputedStyle(el).opacity));
 await page.screenshot({path:'/Users/shiqichen/Desktop/ocr_project/tmp/pdfs/color-viewer-hover.png',fullPage:true});
 await page.keyboard.press('Escape');if(await page.locator('.region.active').count())throw Error('Reset failed');
 const before=await page.locator('#map').getAttribute('viewBox');await page.locator('#zoom-in').click();if(before===await page.locator('#map').getAttribute('viewBox'))throw Error('Zoom failed');
 await page.locator('#page-view').click();console.log('page view',await page.locator('#map').getAttribute('viewBox'));
 await page.setViewportSize({width:390,height:844});await page.screenshot({path:'/Users/shiqichen/Desktop/ocr_project/tmp/pdfs/color-viewer-mobile.png',fullPage:true});
 if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth))throw Error('Horizontal overflow on mobile');
 console.log('errors',errors);if(errors.length)throw Error(errors.join(';'));
 await browser.close();
})().catch(e=>{console.error(e);process.exit(1)});
