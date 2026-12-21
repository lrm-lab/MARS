// Test fixture only. The Python smoke test supplies fresh synthetic identities.
const {chromium} = require('playwright');
const {observe} = require('./ten_browser.cjs');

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
    // Legacy synthetic HTTP fixture only. Normal-login lifecycle is exercised
    // separately by test_qa_reviewer.cjs without injecting a session.
    const observer = s.role === 'observer';
    await page.setExtraHTTPHeaders(observer ? {Authorization:'Bearer '+s.synthetic} : {Cookie:s.synthetic});
    const path = observer ? 'actions/qa/page' : 'qa/results';
    const result = await observe(page,prefix+path+'?batch='+s.batch);
    console.log(JSON.stringify(result));
  }finally{await browser.close();}
})().catch(()=>{process.exitCode=2;});
