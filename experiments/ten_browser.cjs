// Browser-side helper for an already authorised, isolated #181 role launcher.
// The caller owns sign-in. No session material leaves the browser.
async function observe(page, url) {
  await page.goto(url, {waitUntil: 'domcontentloaded'});
  const response = await page.reload({waitUntil: 'domcontentloaded'});
  const rows = await page.locator('article[data-entry][data-revision][data-space]').evaluateAll(
    items => items.map(el => ({
      id: el.dataset.entry, version: Number(el.dataset.revision), space: el.dataset.space,
      title: el.querySelector('h2').innerText, body: el.querySelector('pre').innerText,
      source: el.dataset.source || (el.innerText.includes('mars-publication') ? 'mars-publication' : null),
    })));
  const controls = page.locator('article button,article input,article textarea,article [contenteditable=true]');
  return {status: response.status(), url: page.url(), refreshed: true, rows, readonly: await controls.count() === 0};
}
module.exports = {observe};

async function local() {
  const {chromium} = require(process.env.LEDGER_PLAYWRIGHT || 'playwright');
  const spec = JSON.parse(require('node:fs').readFileSync(0,'utf8'));
  const browser = await chromium.launch({headless:true});
  try {
    for (const width of [1440,390]) {
      const page = await browser.newPage({viewport:{width,height:940},locale:'zh-CN',serviceWorkers:'block'});
      page.setDefaultTimeout(8000);
      await page.route('**/*',route=>{
        const url = new URL(route.request().url());
        return url.origin === spec.origin && url.hostname === '127.0.0.1' ? route.continue() : route.abort();
      });
      if (spec.url) {
        await page.goto(spec.url,{waitUntil:'networkidle'});
        const response=page.waitForResponse(r=>new URL(r.url()).pathname==='/api/entries/'+spec.id);
        await page.reload({waitUntil:'networkidle'});
        const r=await response;
        const data=await r.json();
        const text=await page.locator('#detail').innerText();
        const {id,space,title,body,version,source,origin,origin_message}=data;
        const visible=r.ok() ? id===spec.id && space===spec.space && text.includes(title) && text.includes(body)
          : r.status()===404 && /not found|不存在/i.test(text);
        console.log(JSON.stringify({width,status:r.status(),visible,id,space,title,body,version,source,origin,origin_message}));
        await page.screenshot({path:spec.file+'-'+width+'.png',fullPage:true});
      }
      await page.close();
    }
  } finally { await browser.close(); }
}
if (require.main === module) local().catch(()=>{process.exitCode=1});
