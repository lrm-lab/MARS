import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {once} from 'node:events'
import {resolve} from 'node:path'
const {chromium}=createRequire(import.meta.url)(process.env.LEDGER_PLAYWRIGHT || 'playwright')
const [base,a,b,root,width]=process.argv.slice(2)
const browser=await chromium.launch()
const page=await browser.newPage({viewport:{width:Number(width),height:900},locale:'en-US'})
const errors=[]
page.on('pageerror',err=>errors.push(err.message))
page.setDefaultTimeout(6000)
const btn=name=>page.getByRole('button',{name,exact:true})
const docs=page.locator('.docs')
const go=id=>page.goto(base+'/app/#/w/workspace-a/'+id+'/documents')
const back=()=>btn('Back').click()
const lookup=async()=>{
  await btn('Search documents and memories').click()
  const q=page.getByRole('searchbox')
  await q.fill('Orchid')
  await q.press('Enter')
}
const rows=page.locator('.evidence .doc-row')
const noLeak=async()=>{
  assert.doesNotMatch(await page.locator('body').innerText(),/Orchid|Receipt|14 days|Q-183|Private log|Terms.txt|2 documents/)
  assert.doesNotMatch(page.url(),/Orchid|Receipt|Q-183/)
}
try{
  await go(a)
  await btn('Add document').click()
  const file=page.locator('input[type=file]')
  const title=page.getByLabel('Document title')
  await title.fill('Draft title')
  await file.setInputFiles(resolve(root,'Receipt.pdf'))
  await btn('Discard import').click()
  assert.equal(await title.inputValue(),'Draft title')
  await title.fill('')
  await file.setInputFiles(resolve(root,'scan.pdf'))
  await docs.getByText(/Run OCR/).waitFor()
  assert.ok(await btn('Save document').isDisabled())
  await file.setInputFiles(resolve(root,'Receipt.pdf'))
  await docs.getByText(/2 pages/).waitFor()
  await btn('Save document').click()
  await docs.getByText(/Original file not retained/).waitFor()
  await back()
  await btn('Add document').click()
  await file.setInputFiles({name:'Terms.txt',mimeType:'text/plain',buffer:Buffer.from('Extra\n\nOrchid delivery 20 days')})
  await btn('Save document').click()
  await docs.getByText('Document saved').waitFor()
  await back()
  await lookup()
  await rows.nth(2).waitFor()
  assert.equal(await rows.count(),3)
  assert.match(await rows.filter({hasText:'14 days'}).innerText(),/Page 2 · v1/)
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
  if(process.env.MARS_SHOTS)await page.screenshot({path:resolve(process.env.MARS_SHOTS,width+'-lookup.png'),fullPage:true})
  for(const [text,label] of [['14 days','Page 2'],['20 days','Paragraph 3'],['Q-183','Paragraph 2']]){
    await rows.filter({hasText:text}).click()
    const selected=docs.locator('[aria-current=true]')
    assert.ok((await selected.innerText()).includes(text))
    assert.ok((await selected.innerText()).includes(label))
    await back()
    await rows.nth(2).waitFor()
  }
  await back()
  let release,loaded
  const gate=new Promise(r=>release=r)
  const ready=new Promise(r=>loaded=r)
  await page.route('**/personal-spaces/'+a+'/documents',async route=>{
    const response=await route.fetch()
    loaded()
    await gate
    await route.fulfill({response}).catch(()=>{})
  },{times:1})
  await lookup()
  await ready
  await page.locator('#space').selectOption(b)
  await docs.getByText(/0 documents/).waitFor()
  release()
  await btn('Search documents and memories').click()
  await docs.locator('input').waitFor()
  await noLeak()
  await go(a)
  await lookup()
  await rows.nth(2).waitFor()
  console.log('switch')
  await once(process.stdin,'data')
  process.stdin.pause()
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
  await page.getByRole('alert').filter({hasText:/changed/}).waitFor()
  await noLeak()
  assert.deepEqual(errors,[])
  console.log(width,'scan, PDF preview, text, joint search, 3 source returns, delayed response across spaces, user switch OK')
} catch(e) {
  console.error((await page.locator('body').innerText()).slice(-700))
  throw e
} finally { await browser.close() }
