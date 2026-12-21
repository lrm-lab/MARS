import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {once} from 'node:events'
import {resolve} from 'node:path'
const {chromium}=createRequire(import.meta.url)(process.env.LEDGER_PLAYWRIGHT || 'playwright')
const [base,group,publisher,personal]=process.argv.slice(2)
const browser=await chromium.launch({executablePath:process.env.MARS_GRAPH_BROWSER})
const opened=[]
try {
  for (const width of [390,1440]) for (const locale of ['zh-CN','en-US']) for (const colorScheme of ['dark','light']) {
    const page=await browser.newPage({viewport:{width,height:900},locale,colorScheme})
    opened.push(page)
    page.setDefaultTimeout(7000)
    const errors=[]
    page.on('pageerror',err=>errors.push(err.message))
    await page.goto(base+'/app/#/w/workspace-a/'+group+'/memory')
    await page.locator('nav a[href$="/overview"]').click()
    await page.locator('.ov-metrics').waitFor()
    assert.deepEqual(await page.locator('.ov-metrics strong').allTextContents(),['5','6','5','10'])
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true)
    await page.locator('.ov-metrics button').nth(2).click()
    await page.locator('.ov-row').filter({hasText:'Atlas'}).click()
    await page.locator('.ov-body').filter({hasText:'Atlas -> reviews -> Orion'}).waitFor()
    assert.match(await page.locator('.ov-list article').innerText(),/v1/)
    assert.ok(!(await page.locator('body').innerText()).includes('Private original'))
    const name=locale==='zh-CN'?'知识图谱':'Knowledge graph'
    await page.getByRole('link',{name,exact:true}).click()
    await page.locator('.kg-map').waitFor()
    assert.equal(await page.locator('.kg-viewport g').count(),11)
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true)
    assert.ok(await page.locator('.kg-viewport').evaluate(el=>el.scrollWidth<=el.clientWidth+1))
    if(process.env.MARS_SHOTS) await page.screenshot({path:resolve(process.env.MARS_SHOTS,width+'-'+locale+'-'+colorScheme+'.png'),fullPage:true})
    const node=page.locator('g[aria-label="客户评审会"]')
    await node.focus()
    await page.keyboard.press('Enter')
    await page.locator('.kg-focus .kg-link').first().waitFor()
    assert.equal(await page.locator('.kg-focus .kg-link').count(),4)
    const labels=await page.locator('.kg-focus .kg-link').allInnerTexts()
    assert.equal(new Set(labels).size,4)
    for(const day of ['周一','周四']) {
      assert.ok(labels.some(label=>label.includes('同名记录 · 时间 · '+day) && /[a-f0-9]{8} · v1/.test(label)))
    }
    await page.locator('.kg-focus .kg-link').filter({hasText:'补录的决定'}).click()
    await page.locator('.kg-body').filter({hasText:'周三'}).waitFor()
    assert.match(await page.locator('.kg-focus small').innerText(),/v1/)
    await page.locator('.kg-focus button').first().click()
    await page.getByRole('searchbox').fill('reviews')
    await page.getByRole('searchbox').press('Enter')
    await page.locator('g[aria-label="Orion"]').waitFor()
    assert.equal(await page.locator('.kg-viewport g').count(),3)
    assert.ok(!(await page.locator('body').innerText()).includes('Private original'))
    await page.locator('g[aria-label="团队协作"]').click()
    await page.locator('.kg-body').filter({hasText:'Atlas -> reviews -> Orion'}).waitFor()
    assert.deepEqual(errors,[])
    console.log(width,locale,colorScheme,'graph, entity, source and relation passed')
  }
  await checkClocks()
  console.log('revoke')
  await once(process.stdin,'data')
  process.stdin.pause()
  for (const page of opened) {
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await page.getByRole('alert').waitFor()
    assert.equal(await page.locator('.kg-body, .kg-map, .kg-focus').count(),0)
    assert.ok(!(await page.locator('body').innerText()).includes('Orion'))
    await page.close()
  }
  console.log('All active graph details cleared on revocation')
} finally { await browser.close() }

async function checkClocks() {
  const mobile = {viewport:{width:390,height:860},hasTouch:true,isMobile:true,locale:'zh-CN',timezoneId:'Asia/Shanghai'}
  const writer = await browser.newPage(mobile)
  const east = await browser.newPage(mobile)
  const west = await browser.newPage({viewport:{width:1440,height:900},locale:'en-US',timezoneId:'America/Los_Angeles'})
  const errors=[]
  for (const p of [writer,east,west]) {
    p.setDefaultTimeout(7000)
    p.on('pageerror',e=>errors.push(e.message))
  }
  async function shot(p,name) {
    assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    if (process.env.MARS_SHOTS) await p.screenshot({path:resolve(process.env.MARS_SHOTS,name+'.png'),fullPage:true})
  }
  const button=(p,name)=>p.getByRole('button',{name,exact:true})
  const dialog=writer.getByRole('dialog')
  const update=async (action,version)=>{
    await button(writer,'向小组发布结论').tap()
    await dialog.locator('select').selectOption(group)
    if(action){
      await button(dialog,'查看发布历史与撤回').tap()
      await button(dialog,action+'当前版').tap()
      await dialog.getByLabel(/变更原因/).fill('计划调整')
    }
    if(action!=='撤回'){
      await dialog.getByLabel('标题',{exact:true}).fill('同名记录')
      await dialog.getByLabel('共享结论').fill('Atlas -> reviews -> '+['','May','April','June'][version])
      if(action==='更正'){
        await dialog.getByLabel('变更类型').selectOption('update')
        const effective=dialog.getByLabel(/^生效时间/)
        assert.equal(await effective.inputValue(),'')
        await effective.fill('2022-01-07T09:00')
      }
      const field=dialog.getByLabel(/^发生时间/)
      assert.equal(await field.inputValue(),'')
      if(version!==3) await field.fill('2022-01-06T00:30')
    }
    await button(dialog,action==='撤回'?'预览撤回':'预览发布').tap()
    if(action!=='撤回'){
      await dialog.getByText(version===3?/^发生时间 · 未确认，本版/:/^发生时间 · .*Asia\/Shanghai/).waitFor()
      if(action==='更正')await dialog.getByText(/^后来发生变化 · 生效 .*09:00/).waitFor()
      await shot(writer,'preview-v'+version)
    }
    await button(dialog,action==='撤回'?'确认撤回':'确认发布').tap()
    // The preview already shows the next version before the confirmation POST commits.
    const notice=(action==='撤回'?'已撤回':'已发布到')+' Atlas · v'+version
    await dialog.waitFor({state:'hidden'})
    await writer.getByRole('status').and(writer.getByText(notice,{exact:true})).waitFor()
  }
  await writer.goto(publisher+'/app/#/w/workspace-a/'+personal+'/memory')
  await writer.getByText('Late private note',{exact:true}).first().tap()
  await update('',1)
  for (const p of [east,west]) {
    await p.goto(base+'/app/#/w/workspace-a/'+group+'/graph')
    await p.locator('.group-timeline').waitFor()
    assert.equal(await p.locator('.group-timeline li').count(),6)
    assert.equal(await p.getByText(/首次录入|First recorded/).count(),6)
    assert.equal(await p.locator('.group-timeline .group-clocks').getByText(/本版记录时间|Version recorded/).count(),6)
    assert.equal(await p.locator('.group-timeline li').filter({hasText:/未确认|Unconfirmed/}).count(),5)
    const titles=await p.locator('.group-timeline button').filter({hasText:'同名记录'}).allInnerTexts()
    assert.equal(new Set(titles).size,3)
    const day=p.locator('input[type=date]')
    await day.fill('2022-01-05')
    const empty=p.getByText(/没有符合条件的记忆|No memories in this range/)
    await empty.waitFor()
    if(p===east) await shot(p,'east-recorded')
    await p.locator('.group-filter select').selectOption('event')
    if(p===east) {
      await p.getByText(/按发生时间可见补录/).waitFor()
      await empty.waitFor()
      await shot(p,'east-before')
      await day.fill('2022-01-06')
    }
    const hit=p.locator('.group-timeline button')
    await hit.waitFor()
    assert.equal(await hit.count(),1)
    assert.ok(!(await p.locator('body').innerText()).includes('Private original'))
    await shot(p,p===east?'east-event':'west-event')
    if (p===east) await hit.tap()
    else await hit.click()
    await p.locator('.kg-body').filter({hasText:'May'}).waitFor()
    assert.match(await p.locator('.kg-focus small').innerText(),/v1/)
  }
  const id=(await east.locator('.kg-focus small').innerText()).split(' · ')[1]
  assert.ok(id)
  await update('更正',2)
  // Native hash edits can reuse the default history key in the same tab.
  const tab=await browser.newPage(mobile)
  try {
    const path='/w/workspace-a/'+group+'/graph?entry='+id+'&revision='
    await tab.goto(base+'/app/#'+path+'1')
    const expired=tab.locator('.hg [role=alert]')
    const current=tab.locator('.kg-body').filter({hasText:'April'})
    await expired.waitFor()
    await tab.evaluate(hash=>{location.hash=hash},path+'2')
    await current.waitFor()
    await tab.goBack()
    await expired.waitFor()
    assert.equal(await tab.locator('.kg-body,.kg-map').count(),0)
    await tab.goForward()
    await current.waitFor()
  } finally { await tab.close() }
  async function refresh(){
    await east.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await east.getByRole('alert').waitFor()
    assert.equal(await east.locator('.kg-body,.kg-map,.group-timeline,.kg-focus').count(),0)
    assert.doesNotMatch(await east.locator('body').innerText(),/Atlas -> reviews -> (May|April|June)/)
    await button(east,'查询').tap()
  }
  await refresh()
  await east.locator('.group-timeline button').tap()
  await east.locator('.kg-body').filter({hasText:'April'}).waitFor()
  await east.locator('.kg-focus').getByText(/本版记录时间/).waitFor()
  await shot(east,'east-v2')
  assert.ok((await east.locator('.kg-focus small').innerText()).includes(id+' · v2'))
  await update('更正',3)
  await refresh()
  await east.getByText('没有符合条件的记忆。').waitFor()
  await east.locator('.group-filter select').selectOption('recorded')
  await east.getByText(/不回放旧版/).waitFor()
  await east.getByText('没有符合条件的记忆。').waitFor()
  await button(east,'清除日期').tap()
  await east.locator('.group-timeline button').filter({hasText:'v3'}).tap()
  await east.locator('.kg-body').filter({hasText:'June'}).waitFor()
  await east.locator('.kg-focus').getByText(/未确认/).waitFor()
  assert.ok((await east.locator('.kg-focus small').innerText()).includes(id+' · v3'))
  await shot(east,'east-v3')
  // The graph timestamp is updated_at. Only the publication carries the
  // declared effective instant. v3 cleared the event time independently.
  const audit=await browser.newPage(mobile)
  audit.setDefaultTimeout(7000)
  try {
    const root=base+'/app/#/w/workspace-a/'+group+'/'
    const target='?entry='+id+'&revision=3'
    const clock=await east.locator('.kg-focus .group-clocks').getByText(/^本版记录时间/).innerText()
    const stamp=clock.split(' · ')[1]
    assert.ok(stamp)
    await audit.goto(root+'memory'+target)
    await audit.locator('.pub-review').getByText(/生效 2022\/1\/7 .*09:00/).waitFor()
    await audit.locator('.mem-detail').getByText('本版记录时间',{exact:true}).waitFor()
    await audit.goto(root+'overview')
    await audit.locator('.ov-row').filter({hasText:id.slice(0,8)+' · v3'}).click()
    await audit.locator('.ov-list article').getByText(clock,{exact:true}).waitFor()
    for(const view of ['timeline','library']){
      await audit.goto(root+view+target)
      const detail=audit.locator('.pub-detail')
      await detail.getByText('本版记录时间',{exact:true}).waitFor()
      assert.ok((await detail.innerText()).includes(stamp))
      assert.match(await detail.innerText(),/未确认/)
      assert.doesNotMatch(await detail.innerText(),/当前版生效/)
    }
    console.log('v3 version timestamp, effective time and unconfirmed event verified across five views')
  } finally {await audit.close()}
  await update('撤回',4)
  await refresh()
  await east.locator('.group-timeline').waitFor()
  assert.equal(await east.locator('.group-timeline li').count(),5)
  assert.ok(!(await east.locator('body').innerText()).includes('June'))
  assert.equal(await east.locator('.group-timeline button').filter({hasText:'v3'}).count(),0)
  await shot(east,'east-withdrawn')
  assert.deepEqual(errors,[])
  await Promise.all([writer,east,west].map(p=>p.close()))
  console.log('Mobile confirmation, Shanghai Jan 6 vs Los Angeles Jan 5, undated, two corrections (reconfirm, clear) and withdrawal passed')
}
