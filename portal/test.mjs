import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFile,readdir} from 'node:fs/promises'
import {createServer} from 'node:http'
import {once} from 'node:events'
import {resolve} from 'node:path'

const {chromium} = createRequire(import.meta.url)(process.env.LEDGER_PLAYWRIGHT || 'playwright')
const browser = await chromium.launch()
const assets = new Map([['/app/', 'dist/index.html']])
for (const f of await readdir('dist/assets')) assets.set('/app/assets/'+f, 'dist/assets/'+f)
// Playwright routes intercept only the first request in a redirect chain.
const index = await readFile('dist/index.html')
const server = createServer((req,res)=>{
  if (req.url==='/app/') res.writeHead(200,{'Content-Type':'text/html'}).end(index)
  else res.writeHead(404).end()
})
server.listen(0,'127.0.0.1')
await once(server,'listening')
const site = 'http://127.0.0.1:'+server.address().port
const root = '/coforge/personal-spaces'
const workspace = '40000000-0000-4000-8000-000000000001'
const member = '30000000-0000-4000-8000-000000000001'
const group = {space:'10000000-0000-4000-8000-000000000001', name:'Engineering',
  kind:'shared', owner:true, role:'write'}
const other = {...group, space:'10000000-0000-4000-8000-000000000002', name:'Product', owner:false, role:'read'}
const app = site+'/app/'
const deep = app+'#/w/'+workspace+'/'+group.space+'/memory'

async function check(width, colorScheme) {
  const mobile = width < 500
  const page = await browser.newPage({viewport:{width,height:900}, locale:'en-US', colorScheme,
    hasTouch:mobile, isMobile:mobile})
  page.setDefaultTimeout(6000)
  const errors = [], writes = [], reads = []
  let status = 401, user = 'Morgan', items = [group, other], entryStatus = 200
  const mine = {...group,kind:'user',name:'My notes',space:'10000000-0000-4000-8000-000000000003'}
  let library=null, delay, deniedReads=0, denied=false, personalReads=0, conflicts=0
  page.on('pageerror', e => errors.push(e.message))
  await page.route('**/*', async route => {
    const req = route.request()
    const {origin, pathname:path} = new URL(req.url())
    if (origin !== site) { errors.push('external request'); return route.abort() }
    if (path === '/') return route.fulfill({status:302,headers:{location:'/app/'}})
    if (path === '/coforge/login') {
      status = 200
      return route.fulfill({status:303,headers:{location:new URL(req.url()).searchParams.get('return_to') || new URL(req.url()).searchParams.get('retry_to') || '/app/'}})
    }
    if (assets.has(path)) return route.fulfill({path:resolve(assets.get(path))})
    if (path === '/coforge/session') return route.fulfill({status, json:status === 200 ?
      {user:{workspace_id:workspace, sub:user}} : {}})
    if (path === '/coforge/logout' && req.method() === 'POST') {
      status = 401
      return route.fulfill({json:{ok:true}})
    }
    if (path.startsWith(root)) {
      if (req.headers()['x-mars-member'] !== user || req.headers()['x-mars-workspace'] !== workspace)
        errors.push('missing identity precondition')
      if (req.method() !== 'GET') {
        writes.push({path, data:req.postDataJSON()})
        return route.fulfill({json:writes.at(-1).data})
      }
      if (path === root) return route.fulfill({json:{items}})
      if (path === root+'/'+mine.space+'/personal-overview') {
        personalReads++
        if (conflicts>0) {
          conflicts--
          return route.fulfill({status:409,json:{}})
        }
        if (new URL(req.url()).searchParams.get('order')!=='recent') errors.push('wrong recent order')
        return route.fulfill({json:{space:mine.space,counts:{memories:0,topics:null,threads:null,library},
          items:[],sources:[],next_offset:null}})
      }
      if (path === root+'/'+group.space+'/overview' && denied) {
        deniedReads++
        return route.fulfill({status:404,json:{}})
      }
      if (path===root+'/'+other.space+'/documents' && new URL(req.url()).search==='?capability=1')
        return route.fulfill({status:404,json:{}})
      if (path===root+'/'+mine.space+'/documents' && new URL(req.url()).search==='?capability=1')
        return route.fulfill({json:{space:mine.space,counts:{library}}})
      if (path===root+'/'+mine.space+'/documents' && library===0)
        return route.fulfill({json:{total_documents:0,items:[],next_offset:null}})
      const target = items.find(s=>path===root+'/'+s.space+'/overview')
      if (target) return route.fulfill({json:{
        space:target.space,total:0,items:[],source:'mars-publication',graph:'disabled',entities:null,edges:null}})
      if (path.endsWith('/entries')) {
        const selected = items.find(s => path === root+'/'+s.space+'/entries')
        if (!selected) throw Error('Unexpected scope')
        const title = selected.name+' · '+user
        reads.push(title)
        const pending = delay
        delay = undefined
        if (pending) await pending
        return route.fulfill({status:entryStatus, json:{items:[{id:'sample',title,space:selected.space,provenance:{space:selected.space,entry:'sample',revision:1}}],next_offset:null}})
      }
      if (/\/(clients|members|applications)$/.test(path)) return route.fulfill({json:{items:[]}})
    }
    errors.push(path)
    return route.fulfill({status:404,json:{}})
  })
  const show = text => page.getByText(text,{exact:true}).first().waitFor()
  const noLeak = async text => assert.ok(!(await page.locator('body').innerText()).includes(text))
  const fits = async () => assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth))
  const checkTargets = async () => {
    if (!mobile) return
    const sizes = await page.locator('button:visible, a:visible, select:visible').evaluateAll(els =>
      els.map(el => {
        const {width,height} = el.getBoundingClientRect()
        return [el.getAttribute('aria-label') || el.id || el.textContent, width, height]
      }))
    assert.ok(sizes.length > 0)
    assert.deepEqual(sizes.filter(([,w,h])=>w<44 || h<44),[])
    console.log('Touch targets', sizes.length, 'minimum width and height',
      Math.min(...sizes.map(row=>row[1])),Math.min(...sizes.map(row=>row[2])))
  }
  await page.goto(app)
  await show('Sign in to view your spaces')
  assert.equal(await page.locator('main a').getAttribute('href'),'/coforge/login')
  await page.getByRole('link',{name:'Sign in with CoForge'}).click()
  await show('Engineering · Morgan')
  await page.getByRole('button',{name:'Sign out'}).click()
  await show('Sign in to view your spaces')
  const documents=app+'#/w/'+workspace+'/'+mine.space+'/documents'
  const initialReads=reads.length
  for(const bad of [documents+'?q=x',documents+'?entry='+mine.space+'&revision=1',documents+'#x',
                    documents+'/',documents+'/extra',documents.replace(mine.space,'bad')]){
    await page.goto('about:blank')
    await page.goto(bad)
    await show('Invalid link')
    assert.equal(await page.locator('a[href^="/coforge/login"]').count(),0)
  }
  items=[mine,other]
  library=0
  await page.goto(documents)
  await show('Sign in to view your spaces')
  assert.equal(await page.locator('main a').getAttribute('href'),'/coforge/login?return_to='+encodeURIComponent(documents.slice(site.length)))
  await page.locator('main a').click()
  await page.locator('.doc-empty').waitFor()
  assert.equal(page.url(),documents)
  await page.goto('about:blank')
  await page.goto(documents.replace(mine.space,other.space))
  await show('Personal library unavailable or access denied')
  await page.goto(documents)
  await page.locator('.doc-empty').waitFor()
  await page.reload()
  await page.locator('.doc-empty').waitFor()
  items=[other]
  await page.reload()
  await show('Personal library unavailable or access denied')
  assert.equal(await page.locator('main a').getAttribute('href'),'/coforge/login?retry_to='+encodeURIComponent(documents.slice(site.length)))
  assert.equal(await page.locator('.docs,.heading,.mem-list').count(),0)
  items=[{...mine,owner:false}]
  await page.reload()
  await show('Personal library unavailable or access denied')
  assert.equal(reads.length,initialReads)
  assert.equal(personalReads,0)
  console.log(width,colorScheme,'personal library login, refresh, lost ownership, malformed links passed')
  library=null
  status=401
  await page.goto('about:blank')
  const overview=deep.replace(/memory$/, 'overview')
  items=[other]
  await page.goto(overview)
  await show('Sign in to view your spaces')
  const initial=page.getByRole('link',{name:'Sign in with CoForge'})
  assert.equal(await initial.getAttribute('href'),'/coforge/login?return_to='+encodeURIComponent(overview.slice(site.length)))
  await initial.click()
  await show('Page missing or access denied')
  const choose=page.getByRole('link',{name:'Choose workspace or switch account'})
  assert.equal(await choose.getAttribute('href'),'/coforge/login?retry_to='+encodeURIComponent(overview.slice(site.length)))
  items=[group,other]
  await choose.click()
  await show('No visible publications in this group yet.')
  assert.equal(page.url(),overview)
  assert.equal(await page.locator('#space').inputValue(),group.space)
  // The group list still contains the rejected group. No loop or default-space jump.
  denied=true
  const previous=reads.length
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
  await show('Page missing or access denied')
  assert.equal(page.url(),overview)
  assert.equal(await page.locator('.heading, .ov, #space option[value="'+group.space+'"]').count(),0)
  assert.equal(await choose.getAttribute('href'),'/coforge/login?retry_to='+encodeURIComponent(overview.slice(site.length)))
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
  await page.selectOption('#space',other.space)
  await show('No visible publications in this group yet.')
  assert.equal(page.url(),overview.replace(group.space,other.space))
  assert.equal(await page.locator('#space option[value="'+group.space+'"]').count(),0)
  assert.equal(deniedReads,1)
  assert.equal(reads.length,previous)
  denied=false
  items=[mine,other]
  await page.reload()
  await page.selectOption('#space',mine.space)
  await show('No records')
  assert.deepEqual(await page.locator('.po .ov-metrics strong').allTextContents(),['0'])
  assert.equal(await page.locator('.po .ov-metrics button:disabled').count(),3)
  const connectors=page.locator('.po-side').getByRole('heading',{name:'Connectors'}).locator('..')
  assert.match(await connectors.innerText(),/last activity time.*unavailable/)
  assert.match(await connectors.innerText(),/permissions show what a device can access/)
  assert.match(await connectors.innerText(),/do not show whether it is online/)
  const baseline=personalReads
  conflicts=1
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
  await show('Records changed. The first page of recent updates has been reloaded.')
  assert.equal(personalReads,baseline+2)
  conflicts=2
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
  await show('Records have changed. Refresh to check the current version.')
  assert.equal(await page.locator('.po').count(),0)
  assert.equal(personalReads,baseline+4)
  await page.getByRole('button',{name:'Retry',exact:true}).click()
  await show('No records')
  const beforeDocuments=personalReads
  await page.locator('nav a[href$="/documents"]').click()
  await show('The personal library is unavailable in this space.')
  assert.equal(await page.locator('.doc-add').count(),0)
  assert.equal(personalReads,beforeDocuments)
  library=0
  await page.locator('nav a[href$="/overview"]').click()
  await show('No records')
  assert.deepEqual(await page.locator('.po .ov-metrics strong').allTextContents(),['0','0'])
  const beforeLibrary=personalReads
  await page.locator('.po .ov-metrics button').last().click()
  await page.locator('.doc-empty').waitFor()
  assert.equal(await page.locator('.doc-add').count(),1)
  assert.equal(personalReads,beforeLibrary)
  const beforeDraft=writes.length
  const add=page.locator('.doc-add')
  await add.click()
  const draft=page.locator('.doc-action textarea')
  const keep=page.getByRole('button',{name:'Keep editing'})
  await draft.fill('Unsubmitted changes')
  await page.keyboard.press('Escape')
  await keep.click()
  assert.equal(await draft.inputValue(),'Unsubmitted changes')
  await page.locator('.doc-action button[type=button]').click()
  await keep.waitFor()
  await page.keyboard.press('Escape')
  assert.equal(await draft.inputValue(),'Unsubmitted changes')
  await page.getByRole('button',{name:'Back',exact:true}).click()
  await page.getByRole('button',{name:'Discard changes'}).click()
  await add.click()
  assert.equal(await draft.inputValue(),'')
  await page.keyboard.press('Escape')
  await add.waitFor()
  assert.equal(writes.length,beforeDraft)
  await page.locator('nav a[href$="/overview"]').click()
  await show('No records')
  await fits()
  await page.selectOption('#space',other.space)
  await show('No visible publications in this group yet.')
  items=[{...mine,owner:false},other]
  const previousPersonal=personalReads
  await page.reload()
  await page.selectOption('#space',mine.space)
  await show('My notes · Morgan')
  assert.equal(await page.locator('nav a[href$="/overview"]').count(),0)
  assert.equal(await page.locator('nav a[href$="/documents"]').count(),0)
  assert.equal(personalReads,previousPersonal)
  items=[group,other]
  console.log(width,colorScheme,'personal counts, unavailable collections and non-owner path passed')
  console.log(width,colorScheme,'overview 404, stale picker excluded, other group passed')
  await page.getByRole('button',{name:'Sign out'}).click()
  await show('Sign in to view your spaces')
  console.log(width,colorScheme,'overview return_to, retry_to and original group passed')
  reads.length=0
  await page.goto(deep)
  await show('Sign in to view your spaces')
  assert.equal(await page.locator('main a').getAttribute('href'),'/coforge/login?return_to='+encodeURIComponent(deep.slice(site.length)))
  assert.equal(await page.locator('main a').getAttribute('target'),null)
  await checkTargets()
  for (const [code,label] of [[403,'Access denied'],[412,'Account or workspace changed'],[503,'App unavailable']]) {
    status = code
    await page.reload()
    await show(label)
  }
  status = 200
  items = []
  await page.getByRole('button',{name:'Reload'}).click()
  await show('Page missing or access denied')
  const retry = page.getByRole('link',{name:'Choose workspace or switch account'})
  assert.equal(await retry.getAttribute('href'),'/coforge/login?retry_to='+encodeURIComponent(deep.slice(site.length)))
  await page.getByText('Show available spaces').click()
  await show('No spaces yet')
  items = [group,other]
  const mismatched = deep.replace(workspace,member)
  await page.goto(mismatched)
  await show('This link belongs to another workspace')
  await show(member)
  assert.equal(await retry.getAttribute('href'),'/coforge/login?retry_to='+encodeURIComponent(mismatched.slice(site.length)))
  await fits()
  await checkTargets()
  await page.goto(deep.replace(workspace,'other'))
  await page.reload()
  await show('This link belongs to another workspace')
  await page.goto(deep.replace(group.space,'missing'))
  await show('Page missing or access denied')
  assert.equal(reads.length,0)
  await page.goto(deep)
  await show('Engineering · Morgan')
  await page.reload()
  await show('Engineering · Morgan')
  assert.equal(page.url(),deep)
  assert.equal(await page.locator('html').getAttribute('data-theme'),colorScheme)
  await fits()
  await checkTargets()
  if (process.env.MARS_SHOTS) await page.screenshot({path:resolve(process.env.MARS_SHOTS,width+'-'+colorScheme+'.png')})
  const previousReads=reads.length
  await page.getByRole('link',{name:'Agent private memory'}).click()
  await show('Ownership not verified')
  await noLeak('Engineering · Morgan')
  assert.equal(await page.locator('main input,main button,main select').count(),0)
  await fits()
  await checkTargets()
  if (process.env.MARS_SHOTS) await page.screenshot({path:resolve(process.env.MARS_SHOTS,'owner-'+width+'-'+colorScheme+'.png'),fullPage:true})
  await page.getByRole('button',{name:'Switch to Chinese'}).click()
  await show('尚未验证所有权')
  await show('私有记忆来源')
  await show('团队记忆来源')
  assert.equal(await page.getByText('已选来源未知 · 宿主生效来源未知').count(),2)
  await page.getByText('等待重启时请保留备份').waitFor()
  if (process.env.MARS_SHOTS) await page.screenshot({path:resolve(process.env.MARS_SHOTS,'zh-owner-'+width+'-'+colorScheme+'.png'),fullPage:true})
  await fits()
  await page.getByRole('button',{name:'切换为英文'}).click()
  assert.equal(reads.length,previousReads)
  assert.equal(writes.length,0)
  await page.goto(app+'#/private/another')
  await show('This link belongs to another workspace')
  await page.goto(deep)
  await show('Engineering · Morgan')
  const members = page.getByRole('link',{name:'Members'})
  if (mobile) await members.tap()
  else { await members.focus(); await page.keyboard.press('Enter') }
  await page.locator('h1').getByText('Members').waitFor()
  await noLeak('Engineering · Morgan')
  await page.getByRole('link',{name:'Clients'}).click()
  await page.locator('h1').getByText('Clients').waitFor()
  await page.getByRole('button',{name:'Switch to Chinese'}).click()
  await page.locator('h1').getByText('客户端').waitFor()
  await fits()
  await checkTargets()
  await page.getByRole('button',{name:'切换为英文'}).click()
  await page.getByRole('button',{name:colorScheme === 'light'?'Dark':'Light'}).click()
  await page.locator('html[data-theme="'+(colorScheme==='light'?'dark':'light')+'"]').waitFor()
  // A response belonging to the old panel must never replace the new space.
  const late = Promise.withResolvers()
  delay = late.promise
  const started = page.waitForRequest(r=>r.url().includes(group.space+'/entries'))
  await page.getByRole('link',{name:'Memory',exact:true}).click()
  await started
  await page.selectOption('#space',other.space)
  await show('Product · Morgan')
  late.resolve()
  await page.waitForLoadState('networkidle')
  await noLeak('Engineering · Morgan')
  user = 'Taylor'
  await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  await show('Product · Taylor')
  await noLeak('Morgan')
  entryStatus = 403
  await page.selectOption('#space',group.space)
  await show('Access denied')
  await noLeak('Product · Taylor')
  entryStatus = 200
  await page.getByRole('button',{name:'Reload'}).click()
  await show('Engineering · Taylor')
  await page.getByRole('button',{name:'Sign out'}).click()
  await show('Sign in to view your spaces')
  await noLeak('Taylor')

  // A root redirect must preserve the old hash, including across sign-in.
  const invite = site+'/#workspace='+workspace+'&member='+member+'&kind=agent&role=read'
  await page.goto(invite+'&space='+group.space+'&name=Unverified')
  await show('Sign in to view your spaces')
  await noLeak(member)
  assert.equal(await page.locator('main a').getAttribute('href'),'/coforge/login')
  await page.getByRole('link',{name:'Sign in with CoForge'}).click()
  await show('Review invitation')
  await noLeak('Unverified')
  await page.reload()
  const picker = page.getByLabel('Your groups')
  assert.equal(await picker.inputValue(),'')
  assert.equal(await picker.locator('option').count(),2)
  assert.equal(await page.getByText('Review grant').count(),0)
  await picker.selectOption(group.space)
  await page.getByRole('button',{name:'Review grant'}).click()
  await page.locator('dialog').getByText(new RegExp(member)).waitFor()
  assert.deepEqual(writes,[])
  await page.getByRole('button',{name:'Confirm'}).click()
  await show('Access saved.')
  assert.deepEqual(writes,[{path:root+'/'+group.space+'/members',data:{member,kind:'agent',role:'read',expected_role:null}}])
  await page.goto(invite.replace(workspace,member))
  await show('This link belongs to another workspace')
  await page.goto(invite.replace('kind=agent','kind=app_agent'))
  await show('Invalid link')
  // The new self-service join route also survives a same-tab sign-in.
  status = 401
  await page.goto(app+'#/join/'+workspace+'/'+member)
  await page.reload()
  await page.getByRole('link',{name:'Sign in with CoForge'}).click()
  await show('Request group access')
  assert.equal(await page.getByLabel('Requested access').inputValue(),'read')
  assert.equal(await page.evaluate(()=>sessionStorage.getItem('mars-portal-return')),null)
  assert.equal(writes.length,1)
  await fits()
  assert.deepEqual(errors,[])
  await page.close()
  console.log(width,colorScheme,'navigation, identity reset, legacy invitation passed')
}

try {
  for (const width of [390,1440]) for (const theme of ['light','dark']) await check(width,theme)
} finally { server.close(); await browser.close() }
