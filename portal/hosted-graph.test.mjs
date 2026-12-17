import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {once} from 'node:events'
import {resolve} from 'node:path'
const {chromium}=createRequire(import.meta.url)(process.env.LEDGER_PLAYWRIGHT || 'playwright')
const [base,group]=process.argv.slice(2)
const browser=await chromium.launch({executablePath:process.env.MARS_GRAPH_BROWSER})
const opened=[]
try {
  for (const width of [390,1440]) for (const locale of ['zh-CN','en-US']) for (const colorScheme of ['dark','light']) {
    const page=await browser.newPage({viewport:{width,height:900},locale,colorScheme})
    opened.push(page)
    page.setDefaultTimeout(7000)
    const errors=[]
    page.on('pageerror',err=>errors.push(err.message))
    await page.goto(base+'/app/#/w/workspace-a/'+group+'/memory')
    const name=locale==='zh-CN'?'知识图谱':'Knowledge graph'
    await page.getByRole('link',{name,exact:true}).click()
    await page.locator('.kg-map').waitFor()
    assert.equal(await page.locator('.kg-viewport g').count(),11)
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true)
    assert.ok(await page.locator('.kg-viewport').evaluate(el=>el.scrollWidth<=el.clientWidth+1))
    if(process.env.MARS_SHOTS) await page.screenshot({path:resolve(process.env.MARS_SHOTS,width+'-'+locale+'-'+colorScheme+'.png'),fullPage:true})
    const node=page.locator('g[aria-label="客户评审会"]')
    await node.focus()
    await page.keyboard.press('Enter')
    await page.locator('.kg-focus .kg-link').first().waitFor()
    assert.equal(await page.locator('.kg-focus .kg-link').count(),4)
    const labels=await page.locator('.kg-focus .kg-link').allInnerTexts()
    assert.equal(new Set(labels).size,4)
    for(const day of ['周一','周四']) {
      assert.ok(labels.some(label=>label.includes('同名记录 · 时间 · '+day) && /[a-f0-9]{8} · v1/.test(label)))
    }
    await page.locator('.kg-focus .kg-link').filter({hasText:'补录的决定'}).click()
    await page.locator('.kg-body').filter({hasText:'周三'}).waitFor()
    assert.match(await page.locator('.kg-focus small').innerText(),/v1/)
    await page.locator('.kg-focus button').first().click()
    await page.getByRole('searchbox').fill('reviews')
    await page.getByRole('searchbox').press('Enter')
    await page.locator('g[aria-label="Orion"]').waitFor()
    assert.equal(await page.locator('.kg-viewport g').count(),3)
    assert.ok(!(await page.locator('body').innerText()).includes('Private original'))
    await page.locator('g[aria-label="团队协作"]').click()
    await page.locator('.kg-body').filter({hasText:'Atlas -> reviews -> Orion'}).waitFor()
    assert.deepEqual(errors,[])
    console.log(width,locale,colorScheme,'graph, entity, source and relation passed')
  }
  console.log('revoke')
  await once(process.stdin,'data')
  process.stdin.pause()
  for (const page of opened) {
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await page.getByRole('alert').waitFor()
    assert.equal(await page.locator('.kg-body, .kg-map, .kg-focus').count(),0)
    assert.ok(!(await page.locator('body').innerText()).includes('Orion'))
    await page.close()
  }
  console.log('All active graph details cleared on revocation')
} finally { await browser.close() }
