import assert from 'node:assert/strict'
import {createRequire} from 'node:module'

const {chromium} = createRequire(import.meta.url)(process.env.LEDGER_PLAYWRIGHT || 'playwright')
const origin = 'http://127.0.0.1:'+Number(process.argv[2])
const browser = await chromium.launch()
try {
  for (const width of [390,1440]) {
    const page = await browser.newPage({locale:'en-US',viewport:{width,height:840},hasTouch:width===390})
    page.setDefaultTimeout(6000)
    const errors = []
    page.on('pageerror',e=>errors.push(e.message))
    page.on('request',r=>{ if (new URL(r.url()).origin!==origin || r.method()!=='GET') errors.push('unexpected request') })
    await page.goto(origin+'/app/#/w/demo/group/memory')
    await page.getByText('Sign in to view your spaces').waitFor()
    await page.reload()
    await page.getByText('Sign in to view your spaces').waitFor()
    const login = page.getByRole('link',{name:'Sign in with CoForge'})
    assert.equal(await login.getAttribute('href'),'/coforge/login')
    assert.equal(await login.getAttribute('target'),'_blank')
    assert.ok(await page.evaluate(()=>document.styleSheets.length>0 && innerWidth>=document.documentElement.scrollWidth))
    await page.getByRole('link',{name:'Classic'}).click()
    await page.locator('#sign-in').waitFor()
    assert.equal(page.url(),origin+'/')
    assert.deepEqual(errors,[])
    await page.close()
    console.log(width,'hosted image deep link, sign-in and legacy entry passed')
  }
} finally {await browser.close()}
