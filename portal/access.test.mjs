import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readdir} from 'node:fs/promises'
import {resolve} from 'node:path'
const {chromium}=createRequire(import.meta.url)(process.env.LEDGER_PLAYWRIGHT || 'playwright')
const browser=await chromium.launch()
const origin='http://127.0.0.1:45678', root='/coforge/personal-spaces'
const uuid=n=>'90000000-0000-4000-8000-00000000000'+n
const workspace=uuid(1), personal=uuid(2), group=uuid(3), agent=uuid(4), other=uuid(5)
const assets=new Set((await readdir('dist/assets')).map(name=>'/app/assets/'+name))
try {
for(const width of [390,1440]) {
 const p=await browser.newPage({locale:'zh-CN',viewport:{width,height:900},hasTouch:width===390,isMobile:width===390})
 p.setDefaultTimeout(4500)
 const errors=[],writes=[]
 p.on('pageerror',e=>errors.push(e.name))
 const own={kind:'user',space:personal,role:'write',name:'我的记忆',owner:true}
 const team={kind:'shared',space:group,role:'write',name:'松果协作组',owner:true,agent_invites:true}
 let choose=true, status=200, bad=false, revoked=false, expires=0
 const permissions=['search','read','remember','revise']
 const grants={space:personal,revision:'r1',expires_at:Math.floor(Date.now()/1000)+800,
   items:[{agent,scope:'product',state:'pending',permissions},{agent:other,scope:'development',state:'pending',permissions}]}
 const list=()=>choose ? {needs_default:true,default_revision:'d1',default_space:null,items:[team,{...own,name:'旧笔记',space:uuid(8)},own]} :
   {needs_default:false,default_revision:'d2',default_space:personal,items:[team,{...own,is_default:true,dm_agents:true}]}
 await p.route('**/*',async route=>{
   const req=route.request(),u=new URL(req.url()),path=u.pathname
   const reply=(json,code=200)=>route.fulfill({status:code,json})
   if(u.origin!==origin){errors.push('external');return route.abort()}
   if(path==='/app/'||assets.has(path)) return route.fulfill({path:resolve('dist',path==='/app/'?'index.html':path.slice(5))})
   if(path==='/coforge/session') return reply({user:{workspace_id:workspace,sub:'Morgan'}})
   if(req.headers()['x-mars-member']!=='Morgan'||req.headers()['x-mars-workspace']!==workspace) errors.push('identity')
   const write=req.method()==='POST'
   const body=write && req.postDataJSON()
   if(write) {writes.push(body);if(req.headers().origin!==origin) errors.push('origin')}
   if(path===root && !write) return reply(list())
   if(path===root+'/'+personal+'/default' && write){choose=false;return reply(list())}
   if(path===root+'/'+personal+'/dm-agents'){
     if(status!==200) return reply({},status)
     if(write){
       if(body.action==='confirm') grants.items.forEach(i=>i.state='connected')
       if(body.action==='revoke') grants.items.find(i=>i.agent===body.agent).state='revoked'
       grants.revision+='x'
     }
     return reply(bad?{...grants,space:group}:grants)
   }
   if(path===root+'/'+group+'/members'){
     if(write){revoked=true;return reply(body)}
     return reply({items:revoked?[]:[{kind:'app_agent',member:other,role:'read'}]})
   }
   if(path===root+'/'+group+'/agent-invites'){
     const now=Math.floor(await p.evaluate(()=>Date.now())/1000)
     if(!expires) expires=now+800
     return reply({items:expires<=now?[]:[{member:agent,invite:uuid(9),space:group,expires}]})
   }
   if(path.endsWith('/applications') || path.endsWith('/entries'))return reply({items:[]})
   errors.push(path);return reply({},404)
 })
 const show=s=>p.getByText(s,{exact:true}).first().waitFor()
 const click=s=>p.getByRole('button',{name:s,exact:true}).click()
 const shot=async name=>{
   assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
   if(process.env.MARS_SHOTS)await p.screenshot({path:resolve(process.env.MARS_SHOTS,name+'-'+width+'.png'),fullPage:true})
 }
 await p.goto(origin+'/app/')
 await show('选择默认个人空间')
 assert.equal(await p.getByRole('radio').count(),2)
 assert.equal(await p.locator('input:checked').count(),0)
 await p.getByRole('radio',{name:/我的记忆/}).check()
 await click('设为默认空间')
 await show('还没有个人记忆')
 assert.equal(await p.inputValue('#space'),personal)
 await p.getByRole('link',{name:'Agent 授权'}).click()
 await show('产品 Agent')
 assert.equal(await p.locator('main select').count(),0)
 assert.deepEqual(writes,[{revision:'d1'}])
 await shot('pending')
 await click('确认授权待连接的 Agent')
 await show('已连接')
 assert.equal(await p.getByText('已连接',{exact:true}).count(),2)
 assert.deepEqual(writes.at(-1),{action:'confirm',revision:'r1'})
 await p.getByRole('button',{name:'撤回授权'}).first().click()
 await click('确认撤回')
 await show('已撤回')
 await show('已连接')
 assert.deepEqual(writes.at(-1),{action:'revoke',agent,revision:'r1x'})
 await shot('revoked')
 for(const [code,msg] of [[401,'登录后查看记忆空间'],[403,'没有访问权限'],[404,'刷新核对'],[409,'刷新核对'],[412,'账号或工作区已变化']]){
   status=code;await p.reload();await show(msg)
   assert.ok(!(await p.locator('body').innerText()).includes(agent))
   if(code===403)await shot('denied')
 }
 status=200;bad=true;await p.reload();await show('刷新核对')
 bad=false;grants.expires_at=1;await p.reload();await show('已过期')
 assert.equal(await p.getByRole('button',{name:'撤回授权'}).count(),0)
 assert.equal(writes.length,3)
 await p.clock.install()
 await p.selectOption('#space',group)
 await show('复制邀请')
 const panel=p.locator('.agent-panel')
 assert.equal(await panel.getByRole('button',{name:'撤销'}).count(),1)
 await shot('team')
 await click('撤销');await click('确认');await show('已撤销该授权。')
 assert.deepEqual(writes.at(-1),{member:other,kind:'app_agent',role:null,expected_role:'read'})
 await show('复制邀请')
 await p.clock.fastForward(801000)
 await p.getByRole('alert').filter({hasText:'邀请已过期。'}).waitFor()
 assert.equal(await panel.getByRole('button',{name:'复制邀请'}).count(),0)
 await shot('expired')
 await p.reload()
 await show('没有待领取邀请。若邀请已过期，核对下方名单后重新邀请。')
 assert.equal(await p.getByText(agent,{exact:true}).count(),0)
 await p.getByLabel('接收 Agent 的完整 ID').fill(agent)
 await click('核对邀请')
 await show('确认邀请 Agent')
 assert.equal(writes.length,4)
 assert.deepEqual(errors,[])
 console.log(width,'default, no implicit grant, confirm both, revoke one, 401/403/404/409/412, mismatched view, expired, group revocation and expired invitation passed')
 await p.close()
}
}finally{await browser.close()}
