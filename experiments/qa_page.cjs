// Runs only inside the dedicated deployment role, never the user's browser.
const fs = require('node:fs');
const {observe} = require('./ten_browser.cjs');

async function run(spec) {
  if (spec.role === 'reviewer') {
    // A provider-owned test-only browser, not a human's profile or exported state.
    const owner = await require(spec.test_browser).openDedicatedReviewer();
    try {
      if (owner.identity !== spec.identity || owner.origin !== spec.origin ||
          owner.syntheticOnly !== true || owner.normalLogin !== true)
        throw Error('unconfirmed reviewer');
      const result = spec.url ? await observe(owner.page, spec.url) : {status:200};
      if (spec.url && result.url !== spec.url) throw Error("unexpected destination");
      return {...result, normal_login:true};
    } finally { await owner.close(); }
  }
  if (spec.role !== 'observer') throw Error('unexpected role');
  const {chromium} = require(spec.playwright);
  const browser = await chromium.launch({headless:true, executablePath:spec.chromium});
  try {
    if (!spec.url) return {status:200};
    const url=new URL(spec.url);
    if (url.origin !== spec.origin || url.protocol !== 'https:' ||
        url.pathname !== '/coforge/actions/qa/page' || process.env.COFORGE_APP_TOKEN_FD !== '3')
      throw Error('invalid target');
    // The official CLI hands this single-App grant to this child only. Never place
    // it in a URL, browser context, log, model input or file.
    const grant=fs.readFileSync(3,'utf8').trim();
    if (!grant) throw Error('no grant');
    const page=await browser.newPage({serviceWorkers:'block',javaScriptEnabled:false});
    await page.route('**/*',async route=>{
      if(route.request().url()!==spec.url || route.request().method()!=='GET' ||
         !route.request().isNavigationRequest() || route.request().frame()!==page.mainFrame())
        return route.abort();
      const response=await route.fetch({maxRedirects:0,timeout:10000,
        headers:{accept:'text/html',authorization:'Bearer '+grant}});
      if(response.status()>=300 && response.status()<400) return route.abort();
      return route.fulfill({response});
    });
    return await observe(page,spec.url);
  } finally { await browser.close(); }
}
module.exports={run};
if(require.main===module) {
  run(JSON.parse(fs.readFileSync(0,'utf8'))).then(
    value=>console.log(JSON.stringify(value)),()=>{process.exitCode=2;});
}
