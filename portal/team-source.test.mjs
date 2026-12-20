import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readdir} from 'node:fs/promises'
import {resolve} from 'node:path'

const [origin,workspace,a,b,group,size]=process.argv.slice(2)
const width=Number(size)
const mobile=width===390
const {chromium}=createRequire(import.meta.url)(process.env.LEDGER_PLAYWRIGHT||'playwright')
const browser=await chromium.launch()
try {
  const page=await browser.newPage({viewport:{width,height:960},hasTouch:mobile,
    locale:'en-US',colorScheme:mobile?'dark':'light'})
  page.setDefaultTimeout(6000)
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  const assets=new Map([['/app/','dist/index.html']])
  for(const file of await readdir('dist/assets')) assets.set('/app/assets/'+file,'dist/assets/'+file)
  const pending=Promise.withResolvers(), resume=Promise.withResolvers()
  let hold=true
  await page.route('**/*',async route=>{
    const url=new URL(route.request().url())
    if(url.origin!==origin) throw Error('Expected loopback')
    if(assets.has(url.pathname)) return route.fulfill({path:resolve(assets.get(url.pathname))})
    if(hold && url.searchParams.get('team')===a) {
      hold=false
      const response=await route.fetch()
      pending.resolve()
      await resume.promise
      return route.fulfill({response}).catch(()=>{})
    }
    return route.continue()
  })
  await page.goto(origin+'/app/#/private/'+workspace)
  const agents=page.getByLabel('Choose Agent')
  const press=async el=>{
    if(mobile) await el.tap()
    else {await el.focus();await page.keyboard.press('Space')}
  }
  const button=name=>page.getByRole('button',{name,exact:true})
  const check=page.getByRole('checkbox')
  const fits=async()=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
  await agents.selectOption(a)
  await pending.promise
  await agents.selectOption(b)
  await press(check)
  const none=page.getByText('You and the Agent share no authorized group.')
  await none.waitFor()
  resume.resolve()
  await page.waitForLoadState('networkidle')
  assert.ok(await none.isVisible())
  assert.ok(await button('Review change').isDisabled())
  await agents.selectOption(a)
  await page.getByText('Selected · CoForge native').waitFor()
  await page.getByText(/Channel scope and write destination are unverified/).waitFor()
  await press(check)
  await page.getByLabel('Authorized group').selectOption(group)
  await press(button('Review change'))
  await page.getByText('This CoForge Agent needs a restart').waitFor()
  await fits()
  await press(button('Cancel'))
  await press(button('Review change'))
  await press(button('Confirm selection'))
  await page.getByText('Selected · MARS Design').waitFor()
  await page.getByText('Active on host · CoForge native · Restart pending').waitFor()
  await press(button('Recheck host status'))
  await page.getByText('Settings revision · 1').waitFor()
  await page.getByText('Selected group ID · '+group).waitFor()
  assert.ok((await page.locator('.team-evidence').innerText()).includes(a))
  await page.getByText(/The host has not confirmed/).waitFor()
  if (process.env.MARS_SHOTS) await page.screenshot({path:resolve(process.env.MARS_SHOTS,'source-'+width+'.png'),fullPage:true})
  await fits()
  await page.reload()
  await agents.selectOption(a)
  await page.getByText('Selected · MARS Design').waitFor()
  await press(check)
  await press(button('Review change'))
  await press(button('Confirm selection'))
  await page.getByText('Selected · CoForge native').waitFor()
  await page.getByText(/Channel scope and write destination are unverified/).waitFor()
  await press(check)
  await page.getByLabel('Authorized group').selectOption(group)
  await press(button('Review change'))
  await button('Confirm selection').waitFor()
  await page.context().setOffline(true)
  await page.getByRole('alert').waitFor()
  assert.equal(await button('Confirm selection').count(),0)
  assert.deepEqual(errors,[])
  console.log(width,'same-name Agent race, keyboard/touch, preview, restart, restore, offline passed')
} finally {await browser.close()}
