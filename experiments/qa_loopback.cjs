// Test fixture only. The Python smoke test supplies fresh synthetic identities.
const {chromium} = require('playwright');
const {observe} = require('./ten_browser.cjs');
const {run} = require('./qa_page.cjs');
const fs = require('node:fs');
(async () => {
  const s=JSON.parse(fs.readFileSync(0,'utf8'));
  const url=new URL(s.origin);
  if(url.hostname!=='127.0.0.1' || process.env.MARS_TEST_LOOPBACK!=='1') throw Error();
  const browser=await chromium.launch();
  try {
    const page=await browser.newPage();
    await page.route('**/*',r=>new URL(r.request().url()).origin===s.origin?r.continue():r.abort());
    const prefix=s.origin+'/coforge/';
    let result;
    if(s.role==='observer'){
      await page.setExtraHTTPHeaders({Authorization:'Bearer '+s.synthetic});
      result=await observe(page,prefix+'actions/qa/page?batch='+s.batch);
    }else{
      await page.setExtraHTTPHeaders({Cookie:s.synthetic});
      module.exports.openDedicatedReviewer=async()=>({
        page,identity:s.identity,origin:s.origin,syntheticOnly:true,normalLogin:true,close:()=>page.close(),
      });
      result=await run({...s,test_browser:__filename,url:prefix+'qa/results?batch='+s.batch});
    }
    console.log(JSON.stringify(result));
  }finally{await browser.close();}
})().catch(()=>{process.exitCode=2;});
