// Normal requests through the production-built shell, with synthetic responses.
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
const group = { space:'engineering', name:'研发小组', role:'write', owner:true, kind:'shared' }
const other = { ...group, space:'design', name:'设计小组', role:'read', owner:false }
const personal = { ...group, space:'mine', name:'个人记录', kind:'user', personal_clients:true }

async function check(width, colorScheme) {
  const mobile = width <= 768
  const page = await browser.newPage({viewport:{width,height:900}, locale:'zh-CN', colorScheme, hasTouch:mobile})
  page.setDefaultTimeout(5000)
  const creates=[]
  const errors = [], posts = []
  let member = 'Morgan', revoked = false, revision = 2, pending, original = '个人原文'
  let status = 200
  page.on('pageerror', e => errors.push(e.message))
  // Simulate a transport that finishes even after abort.
  await page.addInitScript(() => {
    const send = window.fetch
    window.fetch = (url,opts) => send(url,{ ...opts, signal:undefined })
  })
  await page.route('**/*', async route => {
    const req = route.request()
    const {origin, pathname:path, searchParams} = new URL(req.url())
    if (origin !== site) throw Error('Unexpected host')
    if (assets.has(path)) return route.fulfill({path:resolve(assets.get(path))})
    const send = (json, status=200) => route.fulfill({json,status})
    if (path === '/coforge/session') return send({user:{workspace_id:'ws',sub:member}})
    assert.equal(req.headers()['x-mars-workspace'],'ws')
    assert.equal(req.headers()['x-mars-member'],member)
    if (path === root) return send({items:revoked ? [other,personal] : [group,other,personal]})
    if (path === root+'/mine/entries' && req.method()==='POST') {
      const note=req.postDataJSON()
      assert.deepEqual(Object.keys(note).sort(),['body','request_id','title'])
      assert.ok(note.request_id && note.title==='私有草稿' && note.body==='测试正文')
      creates.push(note)
      if (creates.length===1) return route.abort()
      assert.deepEqual(creates[0],note)
      return send({id:'new'})
    }
    if (path === root+'/mine/publications/my-note') {
      const body = req.postDataJSON()
      if (body.history) return send({entry:'one',version:3,items:[
        {version:3,state:'current',title:'周五安排',body:'获准的小组结论',recorded_from:'2026-01-07'},
        {version:2,state:'historical',title:'周一安排',body:'历史结论',recorded_from:'2026-01-06'}]})
      if (body.action==='withdraw') {
        assert.deepEqual({...body,confirmation:undefined},{target:group.space,entry:'one',expected_version:3,
          action:'withdraw',reason:'例会取消',confirmation:undefined})
        if (body.confirmation==='withdrawal') return send({withdrawn:true,published:false,revision:4})
        return send({title:'',body:'',confirmation:'withdrawal',revision:3,group:group.name,
          recipients:[{kind:'user',member:'M',role:'write'}]})
      }
      posts.push(body)
      assert.equal(body.target,group.space)
      assert.ok(!JSON.stringify(body).includes(original))
      if (body.confirmation === 'first') return send({},409)
      if (body.confirmation === 'again') return send({published:true,entry:'one',revision:3})
      const recipients = [{kind:'user',member:'M',role:'write'}]
      if (posts.length > 1) recipients.push({kind:'app_agent',member:'ReviewApp',role:'read'})
      return send({...body,revision:2,group:group.name,recipients,confirmation:posts.length === 1?'first':'again'})
    }
    const id = path.split('/')[3]
    if (path.endsWith('/entries') || path.endsWith('/my-note')) {
      const q = searchParams.get('q')
      const later = searchParams.get('offset') === '10'
      const mine = {id:'my-note',title:'仅自己可见',space:id,revision:0,excerpt:original}
      let data
      if (id === 'mine') data = path.endsWith('/my-note') ? {...mine,body:original,version:1,source:mobile?'coforge-dm':'Notes'} : {items:[mine],next_offset:null}
      else {
        assert.ok(req.url().includes('?published=1&'))
        const item = {id:'one',title:id==='design'?'设计稿':later?'第二页':'周五例会 · '+member,
          space:id,provenance:{space:id,entry:'one',revision},excerpt:'例会移至周五上午，地点保持不变。'}
        data = {items:q==='empty'?[]:[item],next_offset:later?null:10}
      }
      const delay = pending
      pending = undefined
      if (delay) { delay.started.resolve(); await delay.release.promise }
      return send(data,status)
    }
    errors.push(path)
    return send({},404)
  })
  const button = name => page.getByRole('button',{name,exact:true})
  const input = page.getByRole('searchbox')
  const select = id => page.selectOption('#space',id)
  const row = page.locator('.mem-list li button').first()
  const show = text => page.getByText(text,{exact:true}).first().waitFor()
  const absent = async text => assert.ok(!(await page.locator('body').textContent()).includes(text),text)
  const fit = async () => {
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth))
    if (mobile) assert.deepEqual(await page.locator('.mem-panel :is(button,input,textarea,select):visible')
      .evaluateAll(els=>els.filter(e=>e.offsetWidth<44 || e.offsetHeight<44).map(e=>[e.outerHTML,e.offsetWidth,e.offsetHeight])),[])
  }
  const search = async q => { await input.fill(q); await input.press('Enter') }
  const defer = () => pending = {started:Promise.withResolvers(),release:Promise.withResolvers()}
  const finish = async p => { p.release.resolve(); await page.waitForLoadState('networkidle') }
  await page.goto(site+'/app/#/w/ws/engineering/memory')
  await show('周五例会 · Morgan')
  assert.equal(await button('新建个人记忆').count(),0)
  await search('empty')
  await show('未找到相关记忆')
  await search('例会')
  await show('全组搜索，含相关结果')
  if (mobile) await button("筛选").click()
  await row.waitFor()
  await button('本页仅标题匹配').click()
  assert.equal(await button('本页仅标题匹配').getAttribute('aria-pressed'),'true')
  await button('本页仅标题匹配').click()
  await button('下一页').click()
  await show('第二页')
  await button('上一页').click()
  await show('周五例会 · Morgan')
  await row.focus()
  await page.keyboard.press('Enter')
  await page.getByText(/以上为发布摘录/).waitFor()
  original = '编辑后尚未发布的内容'
  await absent(original)
  assert.equal(await page.locator('.mem-body').innerText(),'例会移至周五上午，地点保持不变。')
  await show('小组发布记录')
  await fit()
  if (process.env.MARS_SHOTS) await page.screenshot({path:resolve(process.env.MARS_SHOTS,'memory-'+width+'-'+colorScheme+'.png')})
  if (mobile) {
    await button('返回列表').click()
    assert.equal(await input.inputValue(),'例会')
  }
  // The private source was edited. Reopen the unchanged publication.
  await page.waitForLoadState('networkidle')
  await row.click()
  await page.locator('.mem-body').waitFor()
  await absent(original)
  if (mobile) await button('返回列表').click()
  // An actual new edition invalidates the old selection.
  await page.waitForLoadState('networkidle')
  revision++
  await row.click()
  await show('当前版本不可用，请重新查询。')
  await absent('例会移至')
  await button('重新查询').click()
  await row.waitFor()
  status = 409
  await button('下一页').click()
  await show('当前版本不可用，请重新查询。')
  status = 200
  await button('重新查询').click()
  await row.waitFor()
  const late = defer()
  await row.click()
  await late.started.promise
  revoked = true
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
  await show('空间不可用或访问权限已变化。')
  await finish(late)
  await absent('周五例会')
  await absent('例会移至')
  revoked = false
  await select(other.space)
  await show('设计稿')
  const old = defer()
  await search('late')
  await old.started.promise
  member = 'Taylor'
  await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
  await page.locator('.account span').filter({hasText:'Taylor'}).waitFor({state:'attached'})
  await select(group.space)
  await show('周五例会 · Taylor')
  await finish(old)
  await absent('设计稿')
  await select('mine')
  await button('新建个人记忆').click()
  const note=page.getByRole('dialog')
  await note.getByLabel('标题').fill('私有草稿')
  await note.getByLabel('正文').fill('测试正文')
  await fit()
  await button('保存').click()
  await button('重试').click()
  await note.waitFor({state:'detached'})
  assert.equal(creates.length,2)
  await row.click()
  await show(mobile?'个人私信':'Notes')
  await absent('coforge-dm')
  if (mobile) {
    await button('更正个人记忆').click()
    await note.getByLabel('正文').waitFor()
    await button('取消').click()
  } else {
    assert.equal(await button('更正个人记忆').count(),0)
  }
  await button('向小组发布结论').click()
  const dialog = page.getByRole('dialog')
  await dialog.locator('select').selectOption(group.space)
  await dialog.locator('input').fill('周五安排')
  await dialog.locator('textarea').fill('获准的小组结论')
  await fit()
  await button('预览发布').click()
  await button('确认发布').click()
  await show('成员或版本已变化，请重新预览并确认。')
  assert.equal(posts.length,2)
  await button('预览发布').click()
  await dialog.getByText(/ReviewApp/).waitFor()
  await button('确认发布').click()
  await show('已发布到 研发小组 · v3')
  assert.deepEqual(posts.map(p=>p.confirmation),[undefined,'first',undefined,'again'])
  await button('向小组发布结论').click()
  await dialog.locator('select').selectOption(group.space)
  await button('查看发布历史与撤回').click()
  await dialog.getByText(/周一安排/).click()
  await show('历史结论')
  await button('更正当前版').click()
  assert.equal(await dialog.locator('textarea').inputValue(),'获准的小组结论')
  await button('撤回当前版').click()
  await dialog.getByLabel(/变更原因/).fill('例会取消')
  await button('预览撤回').click()
  await show('撤回当前结论，历史版本不会重新生效。')
  await button('确认撤回').click()
  await show('已撤回 研发小组 · v4')
  await page.getByRole('button',{name:'切换为英文'}).click()
  await show('Publish a conclusion')
  await fit()
  assert.deepEqual(errors,[])
  await page.close()
  console.log(width,colorScheme,'published version, pagination, revocation, late responses and reconfirmation passed')
}

// Only the current publication may satisfy an entry hint. Keep membership
// live on error pages even if the selected publication has disappeared.
async function versionLink() {
  const page=await browser.newPage({viewport:{width:390,height:850},locale:'en-US',timezoneId:'America/Los_Angeles'})
  page.setDefaultTimeout(5000)
  const ws='aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
  const space='bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb'
  const id='cccccccc-cccc-cccc-cccc-cccccccccccc'
  const entry={space,id,title:'Archived field plan',excerpt:'Excerpt',provenance:{space,entry:id,revision:2}}
  const group={name:'Garden lab',space,kind:'shared',role:'read',owner:false,graph:true}
  const prefix=site+'/app/#/w/'+ws+'/'+space+'/'
  const ref='?entry='+id+'&revision=2'
  let signed=false,revoked=false,missing=false,reads=0
  const errors=[]
  await page.route('**/*',async route=>{
    const req=route.request()
    const {pathname,search}=new URL(req.url())
    if(assets.has(pathname)) return route.fulfill({path:resolve(assets.get(pathname))})
    const send=(json,status=200)=>route.fulfill({json,status})
    if(pathname==='/coforge/session')return send({user:{workspace_id:ws,sub:'visitor'}},signed?200:401)
    assert.equal(req.headers()['x-mars-workspace'],ws)
    assert.equal(req.headers()['x-mars-member'],'visitor')
    if(pathname===root)return send({items:revoked?[]:[group]})
    const path=pathname.slice((root+'/'+space).length)
    if(path==='/entries' && search.startsWith('?published=1&'))return send({items:[entry],next_offset:null})
    if(path==='/overview')return send({space,graph:'limited',source:'mars-publication',total:1,
      items:[{id,title:entry.title,revision:2,effective_at:'2026-04-12T00:00:00Z'}],entities:null,edges:null})
    if(path==='/graph/'+id && search==='?revision=2') {
      reads++
      return send({space,id,title:entry.title,revision:2,body:'Published version'},missing?404:200)
    }
    errors.push(path)
    return send({},404)
  })
  for(const name of ['memory','graph','timeline','library']) {
    const target=prefix+name+ref
    await page.goto(target)
    assert.equal(await page.locator('main a').getAttribute('href'),'/coforge/login?return_to='+encodeURIComponent(target.slice(site.length)))
  }
  signed=true
  await page.goto(prefix+'memory'+ref+'&body=x')
  await page.getByText('Invalid link').waitFor()
  assert.equal(reads,0)
  await page.goto(prefix+'memory'+ref)
  await page.reload()
  await page.locator('.mem-body').filter({hasText:'Published version'}).waitFor()
  const detail=page.locator('.mem-detail time')
  assert.equal(await detail.innerText(),'4/11/2026 · 17:00:00 · GMT-7')
  await page.getByRole('button',{name:'Switch to Chinese'}).click()
  assert.equal(await detail.innerText(),'2026/4/11 · 17:00:00 · GMT-7')
  await page.getByRole('button',{name:'切换为英文'}).click()
  const changeHash=value=>page.evaluate(value=>{location.hash=value},new URL(prefix+'memory'+ref.slice(0,-1)+value).hash)
  const stale=async()=>{
    await page.getByRole('alert').waitFor()
    assert.equal(await page.locator('.mem-body').count(),0)
    assert.ok(page.url().endsWith('revision=1'))
  }
  await changeHash(1)
  await stale()
  await changeHash(2)
  await detail.waitFor()
  await page.goBack()
  await stale()
  await page.goForward()
  await detail.waitFor()
  await page.keyboard.press('Escape')
  await page.locator('.mem-list li button').waitFor()
  missing=true
  await page.locator('.mem-list li button').click()
  await page.getByRole('alert').waitFor()
  assert.equal(await page.locator('#space').inputValue(),space)
  assert.equal(await page.locator('.mem-body').count(),0)
  const finishes=reads
  revoked=true
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
  await page.locator('.heading').waitFor({state:'detached'})
  await page.getByRole('alert').waitFor()
  assert.doesNotMatch(await page.locator('body').textContent(),/Garden lab|Archived field plan|Published version/)
  assert.equal(reads,finishes)
  assert.deepEqual(errors,[])
  await page.close()
  console.log('Four login hints, invalid parameters, limited graph body, single 404 then group revoke passed')
}

try {
  await versionLink()
  for (const width of [390,1440]) for (const theme of ['light','dark']) await check(width,theme)
} finally { await browser.close() }
