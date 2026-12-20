import {useEffect,useState} from 'react'
import {DeviceHistory} from './DeviceHistory'
import {Link} from 'react-router'
import {getJSON,spacesPath,type Space,type Translate,type User} from './api'
import {uuid,groupLogin} from './launch'

const key='mars-connection'
type Request = {device?:string; ticket:string; client:string; until:number; workspace:string|null; group:string|null}
export let connection:Request|undefined

// Retain only an opaque reference in the initiating tab. No credential, code or group
// membership travels in the login request. Consume the reference on the first return.
export function prepareConnection() {
  const start=location.hash.startsWith('#connect=')
  try {
    const saved=sessionStorage.getItem(key)
    sessionStorage.removeItem(key)
    if(!start && !saved) return false
    const q=new URLSearchParams(location.hash.slice(1))
    const request:Request=start?{
      ticket:q.get('ticket')||'', client:q.get('connect')||'', until:Number(q.get('until'))*1000,
      device:q.get('device')??undefined, workspace:q.get('workspace'),group:q.get('group')
    }:JSON.parse(saved!)
    const {device,ticket,client,until,workspace,group}=request
    if(!/^[A-Za-z0-9_-]{43}$/.test(ticket) || !['Pi','Codex'].includes(client)
      || (device!==undefined && (group!==null || !/^[0-9a-f]{10}$/.test(device)))
      || !Number.isSafeInteger(until) || until>Date.now()+610000
      || ((group!==null||workspace!==null) && !(group && workspace && uuid.test(group)&&uuid.test(workspace)))) throw Error()
    if(start){
      if(!/^http:\/\/127\.0\.0\.1:[0-9]+\/$/.test(document.referrer)) throw Error()
      history.replaceState(null,'','/app/')
      sessionStorage.setItem(key,JSON.stringify(request))
      location.replace(groupLogin(workspace||undefined,group||undefined,'clients')?.initial || '/coforge/login')
      return true
    }
    if(location.hash!==(group?'#/w/'+workspace+'/'+group+'/clients':'')) return false
    connection=request
    window.addEventListener('hashchange',()=>{connection=undefined},{once:true})
    window.addEventListener('pagehide',()=>{connection=undefined},{once:true})
  }catch{
    if(start) history.replaceState(null,'','/app/#/invalid')
  }
  return false
}

export function FirstConnection({user,items,request,t}:{user:User;items:Space[];request:Request;t:Translate}) {
  const {device,group,workspace,client,ticket,until}=request
  const space=items.find(x=>group ? x.space===group && x.kind==='shared' && x.published_clients && user.workspace_id===workspace
    :x.is_default && x.owner && x.kind==='user' && x.personal_clients)
  const [state,set]=useState<'review'|'sending'|'approved'|'cancelled'|'failed'>('review')
  const [expired,expire]=useState(until<=Date.now())
  useEffect(()=>{
    const id=setTimeout(()=>expire(true),Math.max(0,until-Date.now()))
    return ()=>clearTimeout(id)
  },[until])
  const [write,allowWrite]=useState(false)
  const [review,reviewed]=useState<{id:string;writable:boolean}>()
  const id=JSON.stringify([ticket,user.workspace_id,user.sub,space?.space])
  const ready=!device || review?.id===id
  const canWrite=device && ready && review?.writable && space?.personal_writes
  const writable=!!canWrite && write
  useEffect(()=>{
    if(!device || !space || Date.now()>=until) return
    let active=true
    allowWrite(false)
    getJSON<{state:string;space:string;device:string;writable:boolean}>(spacesPath+'?connect',
      {method:'POST',body:JSON.stringify({ticket,client,device,space:space.space,action:'review'})},user)
      .then(result=>{
        if(!active) return
        if(result.state!=='review'||result.device!==device||result.space!==space.space) set('failed')
        else reviewed({id,writable:result.writable===true})
      }).catch(()=>{if(active) set('failed')})
    return ()=>{active=false}
  },[id,device,client,until])
  async function act(action:'approve'|'approve-write'|'cancel'){
    if(state!=='review'||Date.now()>=until) return
    set('sending')
    try{
      const result=await getJSON<{state:string;space?:string;role?:string}>(spacesPath+'?connect',
        {method:'POST',body:JSON.stringify({ticket,client,device,space:space?.space||null,action})},user)
      if(action==='cancel' && result.state==='cancelled') set('cancelled')
      else if(action==='approve-write' && result.state==='confirmed' && result.space===space?.space &&
        result.role==='personal-write') set('approved')
      else if(action==='approve' && result.state==='approved' && result.space===space?.space &&
        result.role===(group?'published':'personal')) set('approved')
      else set('failed')
    }catch{set('failed')}
  }
  return <main className="notice management">
    <h1>{t('连接 MARS 云端','Connect to MARS Cloud')}</h1>
    <p>{client} {device} · {user.name||user.sub} · {user.workspace_slug||user.workspace_id}</p>
    {device && <p>{t('账号','Account')} {user.sub} · {t('工作区','Workspace')} {user.workspace_id}</p>}
    {space && <><h2>{space.name}</h2><p>{space.space}</p>
      <p>{group?t('仅可读取本组现在及以后发布的结论。','Read current and future publications in this group only.')
        :t('本机客户端可读取默认个人空间的当前记录，包含产品与开发两个范围。','This device can read current records in your default personal space, including both product and development scopes.')}</p></>}
    {space && (state==='approved' || (!expired && (state==='review'||state==='sending'))) && <DeviceHistory t={t}/>}
    {state==='approved'?<p role="status">{writable?t('已确认读写。请回到终端检查授权和回读结果。','Read and write confirmed. Check the grant and first read in your terminal.'):t('已授权。请回到终端查看配置路径和首次读取结果。','Approved. Return to the terminal for your profile and first read.')}</p>
      :state==='cancelled'?<p role="status">{t('已取消。可继续使用本机库。','Cancelled. Continue using your local library.')}</p>
      :state==='failed'?<p role="alert">{t('未能核实结果。请检查客户端授权后重新发起。','Check Clients before starting again.')}</p>
      :expired?<p role="alert">{t('请求已过期，请回到终端重新连接。','Expired. Start again from your terminal.')}</p>
      :<>
        {!space && <p role="alert">{t('此账号尚无设备连接权限。请核对账号和空间，获准后重新发起。','Check account and space access, then try again when permitted.')}</p>}
        <p>{t('仅确认刚在自己电脑上发起的请求。不会上传本机库或更改本机默认配置。','Only approve a request you just started on this computer. Your local library and defaults stay unchanged.')}</p>
        {canWrite && <>
          <label><input type="checkbox" checked={write} disabled={state==='sending'}
            onChange={e=>allowWrite(e.currentTarget.checked)}/> {t('允许写入个人记忆','Allow writes to personal memory')}</label>
          <p>{t('可按明确要求新建、更正和撤回个人记录。MARS 不会自动将聊天存入个人空间或发布到团队。已有只读连接保持不变。',
            'Create, correct and withdraw personal notes on request. MARS won’t automatically save chats to this space or publish to the team. Existing readers stay read-only.')}</p>
        </>}
        <div className="review-actions">
          <button disabled={state==='sending'} onClick={()=>act('cancel')}>{t('取消','Cancel')}</button>
          {space && <button className="primary" disabled={!ready||state==='sending'}
            onClick={()=>act(writable?'approve-write':'approve')}>{writable?t('确认读写连接','Confirm read and write access'):t('确认只读连接','Confirm read-only access')}</button>}
        </div>
      </>}
    {space?<a href={'/app/#/w/'+encodeURIComponent(user.workspace_id)+'/'+space.space+'/clients'} onClick={e=>{
      e.preventDefault(); location.replace(e.currentTarget.href); location.reload()
    }}>{t('查看客户端','View clients')}</a>
      :group && <Link to={'/join/'+workspace+'/'+group}>{t('查看原组邀请','View original invitation')}</Link>}
  </main>
}
