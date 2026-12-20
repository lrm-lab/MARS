import { createRequire } from 'node:module'
import { createInterface } from 'node:readline'
import assert from 'node:assert/strict'

const {chromium} = createRequire(import.meta.url)(process.env.LEDGER_PLAYWRIGHT)
const [base, space] = process.argv.slice(2)
const stream = createInterface({input:process.stdin})[Symbol.asyncIterator]()
const browser = await chromium.launch()
try {
  const page = await browser.newPage({viewport:{width:390,height:844},locale:'en-US'})
  page.setDefaultTimeout(9000)
  let issued=0
  page.on('request',r=>{if (r.method()==='POST' && r.url().endsWith('/clients')) issued++})
  const click = name => page.getByRole('button',{name,exact:true}).click()
  const grant = name => page.locator('.grant').filter({hasText:name})
  await page.goto(base+'/app/#/w/workspace-a/'+space+'/clients')
  await page.getByText('Authorize personal writes separately').click()
  assert.ok((await page.locator('body').innerText()).includes('--pair-write'))
  for(const name of ['Pi','Codex']){
    if(name==='Codex') await page.setViewportSize({width:1440,height:900})
    const code=(await stream.next()).value
    await page.getByLabel('Device name').fill(name)
    await page.getByLabel('Pairing code').fill(code)
    await click('Review write access')
    const consent=await page.getByRole('dialog').innerText()
    for (const item of ['alice','workspace-a',space,name,'withdraw',code.slice(-12)]) assert.ok(consent.includes(item))
    await click('Cancel')
    assert.equal(issued,name==='Pi'?0:1)
    await click('Review write access')
    await click('Confirm')
    await grant(name).waitFor()
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
  }
  assert.equal(issued,2)
  for (const name of ['Pi','Codex']) {
    console.log('before-'+name)
    assert.equal((await stream.next()).value,'revoke')
    await grant(name).getByRole('button').click()
    await click('Confirm')
    await grant(name).waitFor({state:'detached'})
    if (name==='Pi') await grant('Codex').waitFor()
  }
  console.log('done')
} finally {
  await browser.close()
  process.stdin.destroy()
}
