import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { resolve } from 'node:path'
import { readdir } from 'node:fs/promises'
const { chromium } = createRequire(import.meta.url)(process.env.LEDGER_PLAYWRIGHT || 'playwright')
const browser = await chromium.launch()
const assets = new Map([['/app/', 'dist/index.html']])
for (const f of await readdir('dist/assets')) assets.set('/app/assets/' + f, 'dist/assets/' + f)
const site = 'https://mars.test'
const root = '/coforge/personal-spaces'
const group = {space:'aaaaaaaa-0000-4000-8000-000000000001',kind:'shared',owner:true,name:'Atlas',role:'write',published_clients:true}
const other = {...group,space:'bbbbbbbb-0000-4000-8000-000000000002',owner:false,role:'read'}
const base = root+'/'+group.space
const url = site+'/app/#/w/ws/'+group.space
const guest = site+'/app/#/join/ws/'+group.space

async function check(width, colorScheme) {
  const page = await browser.newPage({viewport:{width,height:880},locale:'en-US',hasTouch:width<500,colorScheme})
  page.setDefaultTimeout(5000)
  const errors = [], writes = []
  page.on('pageerror', e=>errors.push(e.message))
  let sub = 'owner', available = true, stale = true, offline = false
  const requests = ['guest-a','guest-b'].map(member=>({member,name:'Morgan',role:'read',kind:'user',
    workspace:'ws',space:group.space,request:'review-'+member}))
  const grants = [{role:'read',member:'robot',kind:'app_agent'},{role:'write',member:'robot',kind:'agent'}]
  const devices = ['a','b'].map(credential=>({credential:'id-'+credential,role:'published',name:'Pi'}))
  await page.route('**/*', async route=>{
    const req = route.request()
    const {origin,pathname:path} = new URL(req.url())
    assert.equal(origin,site)
    if (assets.has(path)) return route.fulfill({path:resolve(assets.get(path))})
    const send = (json,status=200)=>route.fulfill({json,status})
    if (path==='/coforge/session') return send({user:{workspace_id:'ws',sub}})
    assert.equal(req.headers()['x-mars-member'],sub)
    assert.equal(req.headers()['x-mars-workspace'],'ws')
    if (req.method()==='GET') {
      if (path===root) return send({items:sub==='owner'?[group,other]:[]})
      if (path===base+'/applications') return available?send({items:requests}):send({},404)
      if (path===base+'/members') return send({items:grants})
      if (path===base+'/clients') return send({items:devices})
      if (path===root+'/'+other.space+'/clients') return send({items:[]})
      errors.push(path)
      return send({},404)
    }
    const data = req.postDataJSON()
    writes.push({path,data})
    if (path===base+'/applications') return send({role:data.role,request:'application',space:group.space})
    if (path===base+'/applications/review-guest-b') {
      assert.deepEqual(data,{member:'guest-b',role:'read',action:'approve'})
      if (stale) {stale=false;return send({},409)}
      requests.pop()
      return send({request:'review-guest-b',action:'approve'})
    }
    if (path===base+'/members') {
      if (data.kind==='agent') {
        assert.deepEqual(data,{role:'read',member:'robot',kind:'agent',expected_role:'write'})
        assert.notEqual(data.expected_role,grants[1].role)
        return send({},409)
      }
      assert.deepEqual(data,{role:null,member:'robot',kind:'app_agent',expected_role:'read'})
      grants.shift()
      return send(data)
    }
    if (path===base+'/clients/id-a') {
      assert.equal(req.method(),'DELETE')
      if (offline) return route.abort()
      devices.shift()
      return send({revoked:true})
    }
    if (path===base+'/clients') {
      assert.deepEqual(data,{name:'Codex',role:'published'})
      const d = {...data,credential:'id-c'}
      devices.push(d)
      return send({...d,token:'illustrative-only',space:group.space})
    }
    errors.push(path)
    return send({},404)
  })
  const button = name=>page.getByRole('button',{name,exact:true})
  const row = text=>page.locator('.grant').filter({hasText:text})
  const seen = text=>page.getByText(text,{exact:true}).first().waitFor()
  const fits = async()=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
  const confirm = ()=>button('Confirm').click()
  await page.goto(url+'/access')
  await seen('guest-b')
  assert.equal(await page.locator('input[readonly]').inputValue(),guest)
  await fits()
  if (process.env.MARS_SHOTS) await page.screenshot({path:resolve(process.env.MARS_SHOTS,'access-'+width+'-'+colorScheme+'.png')})
  await row('guest-b').getByRole('button',{name:'Review'}).click()
  await page.keyboard.press('Escape')
  assert.equal(writes.length,0)
  await row('guest-b').getByRole('button',{name:'Review'}).click()
  await confirm()
  await seen('Request or access changed. Review again.')
  await row('guest-b').getByRole('button',{name:'Review'}).click()
  await confirm()
  await seen('Review completed.')
  await seen('guest-a')
  // A direct grant must not silently change an existing role.
  const form = page.locator('[data-grant=member]')
  assert.equal(await form.getByLabel('Recipient type').inputValue(),'')
  assert.ok(await form.locator('input').isDisabled())
  assert.ok(await button('Review grant').isDisabled())
  await form.getByLabel('Recipient type').selectOption('user')
  await form.locator('input').fill('owner')
  assert.ok(await button('Review grant').isDisabled())
  await form.getByLabel('Recipient type').selectOption('agent')
  await form.locator('input').fill('robot')
  assert.ok(await button('Review grant').isDisabled())
  const priorWrites = writes.length
  await row('Agent · Read and write').getByRole('button',{name:'Make reader'}).click()
  grants[1].role = 'read'
  await confirm()
  await seen('Request or access changed. Review again.')
  assert.equal(writes.length,priorWrites+1)
  await seen('Agent · Read only')
  await row('App reader').getByRole('button').click()
  await confirm()
  await seen('Grant revoked.')
  await seen('Agent · Read only')
  assert.equal(grants.length,1)
  available = false
  await button('Refresh').click()
  await seen('Feature unavailable or access denied.')
  assert.equal(await page.locator('input[readonly]').count(),0)
  await page.getByRole('link',{name:'Clients'}).click()
  await seen('id-a')
  offline = true
  await row('id-a').getByRole('button').click()
  await confirm()
  await seen('Outcome unknown. Reload to verify.')
  await seen('id-a')
  offline = false
  await row('id-a').getByRole('button').click()
  await confirm()
  await seen('Device disconnected.')
  await seen('id-b')
  assert.equal(await row('id-a').count(),0)
  await page.locator('.manual-device summary').last().click()
  await page.getByPlaceholder('Pi / Codex').fill('Codex')
  await button('Connect device').click()
  await confirm()
  await seen('id-c')
  assert.equal(await page.locator('input[type=password][readonly]').inputValue(),'illustrative-only')
  await fits()
  await page.selectOption('#space',other.space)
  await seen('No connections.')
  assert.equal(await page.locator('input[type=password][readonly]').count(),0)
  assert.equal(await page.getByText('CoForge App readers').count(),0)
  await page.getByRole('link',{name:'Members'}).click()
  await seen('Only the group owner can manage grants.')
  sub = 'guest'
  available = true
  const count = writes.length
  await page.goto(guest.replace('/ws/','/different/'))
  await page.reload()
  await seen('This link belongs to another workspace')
  await page.goto(guest)
  await seen('Request group access')
  await page.selectOption('select','write')
  await button('Review request').click()
  assert.equal(writes.length,count)
  await confirm()
  await seen('Submitted for owner review.')
  assert.deepEqual(writes.at(-1),{path:base+'/applications',data:{role:'write'}})
  assert.deepEqual(errors,[])
  await page.close()
  console.log(width,colorScheme,'applications, independent grants and device controls passed')
}
try {
  for (const width of [390,1440]) for (const theme of ['light','dark']) await check(width,theme)
} finally {await browser.close()}
