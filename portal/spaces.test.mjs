import assert from 'node:assert/strict'
import {spawn} from 'node:child_process'
import {once} from 'node:events'
import {createInterface} from 'node:readline'
import {createRequire} from 'node:module'
import {resolve} from 'node:path'

const {chromium} = createRequire(import.meta.url)(process.env.LEDGER_PLAYWRIGHT || 'playwright')
const browser = await chromium.launch()
const api = '/coforge/personal-spaces'
const agent = '30000000-0000-4000-8000-000000000001'
const button = (p,name)=>p.getByRole('button',{name,exact:true})
const link = (p,name)=>p.getByRole('link',{name,exact:true})
const visible = (p,text)=>p.getByText(text,{exact:true}).first().waitFor()
const row = (p,text)=>p.locator('.grant').filter({hasText:text})
async function confirm(p) {
  await button(p,'Confirm').click()
  await p.getByRole('dialog').waitFor({state:'detached'})
}
async function shot(p,width,topic) {
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
  if (process.env.MARS_SHOTS) await p.screenshot({path:resolve(process.env.MARS_SHOTS,topic+'-'+width+'.png'),fullPage:true})
}

async function run(width) {
  const server = spawn('python3',['../tests/portal_accounts.py'],{stdio:['pipe','pipe','inherit']})
  const lines = createInterface({input:server.stdout})
  const [line] = await once(lines,'line',{signal:AbortSignal.timeout(15000)})
  const origins = JSON.parse(line)
  const errors = []
  async function visit(sub) {
    const p = await browser.newPage({locale:'en-US',viewport:{width,height:900},hasTouch:width<500})
    p.setDefaultTimeout(8000)
    p.on('pageerror',e=>errors.push(e.message))
    p.on('request',r=>{
      const url = new URL(r.url())
      if (url.origin!==origins[sub]) errors.push('Unexpected origin')
      if (url.pathname.startsWith(api)) {
        if (r.headers()['x-mars-member']!==sub || r.headers()['x-mars-workspace']!=='workspace-test')
          errors.push('Missing identity preconditions')
      }
    })
    await p.goto(origins[sub])
    await visible(p,'No spaces yet')
    assert.equal(new URL(p.url()).pathname,'/app/')
    return p
  }
  try {
    const a = await visit('owner'), b = await visit('guest')
    async function create(name,kind) {
      await button(a,'New space').click()
      const dialog = a.getByRole('dialog')
      for (const field of ['Space name','Space type']) {
        const input = dialog.getByLabel(field)
        assert.ok(await input.evaluate(el=>{
          const {left,top,width,height}=el.getBoundingClientRect()
          return document.elementFromPoint(left+width/2,top+height/2)===el
        }),field)
      }
      await dialog.getByLabel('Space name').fill(name)
      await dialog.getByLabel('Space type').selectOption(kind)
      await shot(a,width,'creation-'+kind)
      await button(a,'Create').click()
      await visible(a,kind==='user'?'No private memories yet':'No publications yet')
      return a.locator('#space').inputValue()
    }
    const personal = await create('Notes','user')
    await button(a,'New space').click()
    await a.getByLabel('Space name').fill('Notes')
    await a.getByLabel('Space type').selectOption('shared')
    await visible(a,'Another space type already uses this name.')
    assert.ok(await button(a,'Create').isDisabled())
    await a.keyboard.press('Escape')
    const group = await create('Atlas','shared')
    assert.notEqual(group,personal)
    await a.reload()
    await visible(a,'No publications yet')
    assert.equal(await a.locator('#space').inputValue(),group)
    await link(a,'Members').click()
    const join = await a.getByLabel(/Request link/).inputValue()
    await b.goto(origins.guest+new URL(join).pathname+new URL(join).hash)
    await button(b,'Review request').click()
    await confirm(b)
    await visible(b,'Submitted for owner review.')
    await button(a,'Refresh').click()
    await button(row(a,'guest'),'Review').click()
    await confirm(a)
    await visible(a,'Review completed.')
    await b.reload()
    await visible(b,'No publications yet')
    await link(b,'Members').click()
    await visible(b,'Only the group owner can manage grants.')
    assert.equal(await b.getByText('Review grant').count(),0)
    // Both accounts are named Morgan. Access is scoped to the subject, not the label.
    // A read-only member cannot list private entries or administer the group.
    const denied = await b.evaluate(async ({api,group,personal})=>{
      const headers={'X-MARS-Member':'guest','X-MARS-Workspace':'workspace-test','Content-Type':'application/json'}
      const privateList=await fetch(api+'/'+personal+'/entries',{headers})
      const write=await fetch(api+'/'+group+'/members',{method:'POST',headers,body:JSON.stringify({member:'third',role:'write'})})
      return [privateList.status,write.status]
    },{api,group,personal})
    assert.deepEqual(denied,[404,404])
    // A second owner window reviewed a revoke before the first changed the role.
    const other = await browser.newPage({locale:'en-US',viewport:{width,height:900}})
    other.setDefaultTimeout(8000)
    await other.goto(a.url())
    await button(row(other,'guest'),'Revoke').click()
    await button(row(a,'guest'),'Make editor').click()
    await confirm(a)
    await button(row(a,'guest'),'Make reader').waitFor()
    const conflict = other.waitForResponse(r=>r.url().endsWith('/members') && r.request().method()==='POST')
    await confirm(other)
    assert.equal((await conflict).status(),409)
    await visible(other,'Request or access changed. Review again.')
    await button(row(other,'guest'),'Make reader').waitFor()
    await shot(other,width,'conflict')
    await other.close()
    await button(row(a,'guest'),'Make reader').click()
    await confirm(a)
    await button(row(a,'guest'),'Make editor').waitFor()

    async function grant(kind,member) {
      const form = a.locator('.grant-form')
      await form.getByLabel('Recipient type').selectOption(kind)
      await form.locator('input').fill(member)
      if (kind==='app_agent') {
        assert.ok(await form.getByLabel('Access level').isDisabled())
        assert.equal(await form.getByLabel('Access level').inputValue(),'read')
      }
      await button(a,'Review grant').click()
      await a.getByRole('dialog').getByText(new RegExp(member)).waitFor()
      await confirm(a)
      await visible(a,'Access saved.')
      await a.locator('.grant-form').waitFor()
    }
    await grant('agent',agent)
    await grant('app_agent',agent)
    await row(a,'App reader').waitFor()
    assert.equal(await row(a,agent).count(),2)
    assert.equal(await button(row(a,'App reader'),'Make editor').count(),0)
    await shot(a,width,'owner')
    await button(row(a,'App reader'),'Revoke').click()
    await confirm(a)
    await visible(a,'Grant revoked.')
    await button(row(a,'Agent · Read only'),'Make editor').click()
    await confirm(a)
    await visible(a,'Agent · Read and write')
    await button(row(a,'Agent · Read and write'),'Revoke').click()
    await confirm(a)
    await visible(a,'Grant revoked.')
    await a.selectOption('#space',personal)
    await link(a,'Memory').click()
    await button(a,'New private memory').click()
    await a.getByRole('dialog').getByLabel('Title').fill('Private agenda')
    await a.getByRole('dialog').getByLabel('Body').fill('Private details')
    await button(a,'Save').click()
    await a.getByText('Private agenda',{exact:true}).first().click()
    await button(a,'Publish a conclusion').click()
    const publish=a.getByRole('dialog')
    await publish.locator('select').selectOption(group)
    await publish.locator('input').fill('Team meeting')
    await publish.locator('textarea').fill('Thursday')
    await button(a,'Preview').click()
    await button(a,'Confirm publication').click()
    await visible(a,'Published to Atlas · v1')
    await link(b,'Memory').click()
    await visible(b,'Team meeting')
    assert.ok(!(await b.locator('body').innerText()).includes('Private details'))
    assert.equal(await b.locator('#space option').count(),1)
    await link(b,'Clients').click()
    await b.getByPlaceholder('Pi / Codex').fill('Pi test')
    await button(b,'Connect device').click()
    await confirm(b)
    await button(b,'Dismiss').click()
    await button(row(b,'Pi test'),'Disconnect').click()
    await confirm(b)
    await visible(b,'Device disconnected.')
    await a.selectOption('#space',group)
    await link(a,'Members').click()
    await button(row(a,'guest'),'Revoke').click()
    await confirm(a)
    await visible(a,'Grant revoked.')
    await b.reload()
    await visible(b,'No spaces yet')
    await grant('user','guest')
    await b.reload()
    await visible(b,'No connections.')
    await link(b,'Memory').click()
    await visible(b,'Team meeting')
    assert.deepEqual(errors,[])
    await a.close()
    await b.close()
    console.log(width,'two profiles, create, review, edit, stale revoke 409, independent grants, publication, device, revoke and regrant passed')
  } finally {server.stdin.end();lines.close()}
}
try {
  for(const width of [390,1440]) await run(width)
} finally {await browser.close()}
