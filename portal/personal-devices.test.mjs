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
  await page.getByRole('dialog').locator('textarea').fill('Review Monday')
  await click('Save')
  await click('Weekly Review Monday')
  await page.getByText('v1',{exact:true}).waitFor()
  await wait('created')
  await page.setViewportSize({width:1440,height:900})
  await click('Correct private memory')
  await page.getByRole('dialog').locator('textarea').fill('Review Friday')
  const saved = page.waitForResponse(r => r.request().method()==='POST' && r.url().includes('/entries/'))
  await click('Save')
  assert.equal((await saved).status(),200)
  await click('Weekly Review Friday')
  await page.getByText('v2',{exact:true}).waitFor()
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
