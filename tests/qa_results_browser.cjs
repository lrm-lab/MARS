const fs = require('node:fs');
const assert = require('node:assert/strict');
const {chromium} = require(process.env.LEDGER_PLAYWRIGHT || 'playwright');
(async () => {
  const spec=JSON.parse(fs.readFileSync(0,'utf8'));
  assert.equal(process.env.MARS_TEST_LOOPBACK,'1');
  assert.equal(new URL(spec.origin).hostname,'127.0.0.1');
  const browser=await chromium.launch();
  try {
    for (const width of [390,1440]) {
      const page=await browser.newPage({viewport:{width,height:900}, serviceWorkers:'block'});
      await page.route('**/*', r=>new URL(r.request().url()).origin===spec.origin?r.continue():r.abort());
      await page.setExtraHTTPHeaders({Cookie:spec.cookie});
      const base=spec.origin+'/coforge/qa/results?';
      async function visit(query,status){
        await page.goto(base+query);
        const response=await page.reload();
        assert.equal(response.status(),status);
        assert.equal(response.headers()['cache-control'],'no-store');
        const html=await page.content();
        assert.doesNotMatch(html,/Superseded text|Withdrawn text|Rejected text|Other round/);
        if(status!==200) assert.equal(await page.locator('article, li, a').count(),0);
        assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      }
      async function shot(name){
        if(process.env.QA_IMAGES) await page.screenshot({
          path:process.env.QA_IMAGES+'/'+spec.label+'-'+name+'-'+width+'.png',fullPage:true});
      }
      await visit('round='+spec.rounds[0],spec.expected);
      if(spec.expected===200){
        assert.ok((await page.locator('small').innerText()).includes(spec.rounds[0]));
        const rows=page.locator('li');
        assert.equal(await rows.count(),10);
        const notes=['验收退回','批次过期','执行中断'];
        for(let i=0;i<10;i++){
          const row=rows.nth(i);
          assert.equal(await row.locator('span').first().innerText(),'第 '+String(i+1).padStart(2,'0')+' 题');
          const failed=[1,3,9].indexOf(i);
          if(failed>=0){
            assert.equal(await row.locator('a').count(),0);
            assert.ok((await row.innerText()).includes(notes[failed]));
            assert.ok(!(await page.content()).includes(spec.batches[i]));
          }else{
            assert.equal(await row.locator('a').getAttribute('href'),'/coforge/qa/results?batch='+spec.batches[i]);
            assert.equal(await row.locator('strong').innerText(),'已关窗');
          }
        }
        await shot('summary');
        await rows.nth(5).locator('a').click();
        await page.reload();
        const article=page.locator('article');
        assert.equal(await article.count(),1);
        assert.equal(await article.getAttribute('data-entry'),spec.entry);
        assert.equal(await article.getAttribute('data-revision'),'2');
        assert.match(await article.innerText(),/mars-publication/);
        assert.equal(await article.locator('pre').innerText(),'周四下午三点在南门交接。');
        assert.equal(await page.locator('input,button,form,textarea').count(),0);
        assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
        await shot('current');
        await visit('round='+spec.rounds[1],200);
        assert.equal(await rows.count(),10);
        assert.ok((await page.locator('small').innerText()).includes(spec.rounds[1]));
        assert.equal(await page.locator('a').count(),1);
        assert.deepEqual(await page.locator('strong').allInnerTexts(),
          ['已关窗','未通过',...Array(8).fill('未验')]);
        await shot('partial');
        for(const i of [1,3,9]) await visit('batch='+spec.batches[i],403);
      }else await visit('batch='+spec.batches[5],403);
      console.log(spec.label,width,'summary and detail',spec.expected,'OK');
      await page.close();
    }
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
