// A disposable browser replaces the desktop's URL handler in the native CLI test.
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {createInterface} from 'node:readline'
import {join} from 'node:path'
const {chromium}=createRequire(import.meta.url)(process.env.LEDGER_PLAYWRIGHT||'playwright')
const lines=createInterface({input:process.stdin})[Symbol.asyncIterator]()
const read=async()=>JSON.parse((await lines.next()).value)
const {host,group,width,client,control}=await read()
const browser=await chromium.launch()
try {
  const page=await browser.newPage({locale:'zh-CN',viewport:{width,height:900}})
  page.setDefaultTimeout(8000)
  let posts=0, leaked=false
  page.on('request',r=>{
    if(r.url().includes('G1.') || (r.headers().referer||'').includes('G1.')) leaked=true
    if(r.method()==='POST' && r.url().endsWith('/clients')) posts++
  })
  if(control) {
    // A pasted link with no local-launch referrer must not offer approval.
    await page.goto(host+'/app/#device=Pi&code=G1.'+group+'.1999999999.'+'0'.repeat(64)+'.'+'0'.repeat(64))
    await page.getByText(/请在本机登录正确的账号/).waitFor()
    assert.equal(page.url(),host+'/app/#/pair')
    assert.equal(posts,0)
  }
  await page.goto(host+'/app/#/w/workspace-test/'+group+'/clients')
  await page.evaluate(()=>Object.defineProperty(navigator,'clipboard',{value:{writeText:async value=>{window.copied=value}}}))
  await page.getByRole('button',{name:'复制接入指令'}).click()
  await page.getByText('已复制接入指令。').waitFor()
  const prompt=await page.evaluate(()=>window.copied)
  assert.ok(prompt.includes(group) && prompt.includes('--browser CLIENT') && !prompt.includes('G1.'))
  console.log(JSON.stringify({prompt}))
  const {url}=await read()
  assert.ok(/^http:\/\/127\.0\.0\.1:\d+\/[a-zA-Z0-9_-]+$/.test(url))
  await page.goto(url)
  const confirm=page.getByRole('button',{name:'确认只读连接'})
  await confirm.waitFor()
  assert.equal(page.url(),host+'/app/#/pair')
  const text=await page.locator('body').innerText()
  for(const label of [client,'Atlas',group,'workspace-test','guest']) assert.ok(text.includes(label))
  assert.ok(!text.includes('G1.') && !leaked && posts===0)
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth &&
    !JSON.stringify([sessionStorage,localStorage]).includes('G1.')))
  if(!control && process.env.MARS_SHOTS) await page.screenshot({path:join(process.env.MARS_SHOTS,'approval-'+client+'.png'),fullPage:true})
  console.log(JSON.stringify({pending:true}))
  const {approve}=await read()
  if(approve) {
    await confirm.click()
    await page.getByText(/已批准。设备/).waitFor()
    assert.equal(posts,1)
  } else {
    await page.getByRole('button',{name:'取消'}).click()
    await page.getByText(/已取消，未授权/).waitFor()
    assert.equal(posts,0)
  }
  assert.ok(!leaked)
  console.log(JSON.stringify({posts}))
} finally { await browser.close();process.stdin.destroy() }
