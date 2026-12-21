import { createRequire } from 'node:module'
import { createInterface } from 'node:readline'
import assert from 'node:assert/strict'

const {chromium} = createRequire(import.meta.url)(process.env.LEDGER_PLAYWRIGHT)
const [base, space] = process.argv.slice(2)
const stream = createInterface({ input:process.stdin })[Symbol.asyncIterator]()
const browser = await chromium.launch()
try {
  const page = await browser.newPage({viewport:{width:390,height:844},locale:'en-US'})
  page.setDefaultTimeout(6000)
  const visit = name => page.goto(base+'/app/#/w/workspace-a/'+space+'/'+name)
  const click = name => page.getByRole('button',{name,exact:true}).click()
  const wait = async stage => {
    console.log(stage)
    assert.equal((await stream.next()).value,'next')
  }
  await visit('clients')
  for (const name of ['Pi','Codex']) {
    await page.getByLabel('Device name').fill(name)
    await page.getByLabel('Pairing code').fill((await stream.next()).value)
    await click('Review device')
    await click('Confirm')
    await page.locator('.grant').filter({hasText:name}).waitFor()
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
  }
  await visit('memory')
  await click('New private memory')
  await page.getByLabel('Title',{exact:true}).fill('Weekly')
  const original = 'Review Monday '+ '周报🚀'.repeat(4001)
  await page.getByRole('dialog').locator('textarea').fill(original)
  await click('Save')
  const detail = page.locator('.mem-detail')
  const openWeekly = async (version, body) => {
    const row = page.locator('.mem-list li button').filter({has:page.getByText('Weekly',{exact:true})})
    await row.getByText(version,{exact:true}).waitFor()
    await row.click()
    await detail.getByRole('heading',{name:'Weekly',exact:true}).waitFor()
    await detail.locator('.mem-meta').getByText(version,{exact:true}).waitFor()
    assert.equal(await detail.locator('.mem-body').textContent(),body)
  }
  await openWeekly('v1',original)
  await wait('created')
  await page.setViewportSize({width:1440,height:900})
  await click('Correct private memory')
  await page.getByRole('dialog').locator('textarea').fill('Review Friday')
  const saved = page.waitForResponse(r => r.request().method()==='POST' && r.url().includes('/entries/'))
  await click('Save')
  const response=await saved
  assert.equal(response.status(),200)
  const {id,version}=await response.json()
  assert.equal(version,2)
  assert.equal(response.request().postDataJSON().expected_body_length,Array.from(original).length)
  const originalRequest=response.request()
  const stale=await page.evaluate(async ({url,headers,body})=>{
    const result=await fetch(url,{method:'POST',headers,body})
    return result.status
  },{url:originalRequest.url(),headers:originalRequest.headers(),body:originalRequest.postData()})
  assert.equal(stale,409)
  assert.ok(originalRequest.url().endsWith('/entries/'+id))
  await openWeekly('v2','Review Friday')
  await detail.getByText(id,{exact:true}).waitFor()
  await wait('corrected')
  await visit('clients')
  await page.locator('.grant').filter({hasText:'Pi'}).getByRole('button').click()
  await click('Confirm')
  await page.locator('.grant').filter({hasText:'Pi'}).waitFor({state:'detached'})
  await page.locator('.grant').filter({hasText:'Codex'}).waitFor()
  await wait('revoked')
} finally {
  await browser.close()
  process.stdin.destroy()
}
