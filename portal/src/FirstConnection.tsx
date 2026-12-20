import {useEffect,useState} from 'react'
import {Link} from 'react-router'
import {getJSON,spacesPath,type Space,type Translate,type User} from './api'
import {uuid,groupLogin} from './launch'

const key='mars-connection'
type Request = {ticket:string; client:string; until:number; workspace:string|null; group:string|null}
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
      workspace:q.get('workspace'),group:q.get('group')
    }:JSON.parse(saved!)
    const {ticket,client,until,workspace,group}=request
    if(!/^[A-Za-z0-9_-]{43}$/.test(ticket) || !['Pi','Codex'].includes(client)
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
  const {group,workspace,client,ticket,until}=request
  const space=items.find(x=>group ? x.space===group && x.kind==='shared' && x.published_clients && user.workspace_id===workspace
    :x.is_default && x.owner && x.kind==='user' && x.personal_clients)
  const [state,set]=useState<'review'|'sending'|'approved'|'cancelled'|'failed'>('review')
  const [expired,expire]=useState(until<=Date.now())
  useEffect(()=>{
    const id=setTimeout(()=>expire(true),Math.max(0,until-Date.now()))
    return ()=>clearTimeout(id)
  },[until])
  async function act(action:'approve'|'cancel'){
    if(state!=='review'||Date.now()>=until) return
    set('sending')
    try{
      const result=await getJSON<{state:string;space?:string;role?:string}>(spacesPath+'?connect',
        {method:'POST',body:JSON.stringify({ticket,client,space:space?.space||null,action})},user)
      if(action==='cancel' && result.state==='cancelled') set('cancelled')
      else if(action==='approve' && result.state==='approved' && result.space===space?.space &&
        result.role===(group?'published':'personal')) set('approved')
      else set('failed')
    }catch{set('failed')}
  }
  return <main className="notice management">
    <h1>{t('连接 MARS 云端','Connect to MARS Cloud')}</h1>
    <p>{client} · {user.name||user.sub} · {user.workspace_slug||user.workspace_id}</p>
    {space && <><h2>{space.name}</h2><p>{space.space}</p>
      <p>{group?t('仅可读取本组现在及以后发布的结论。','Read current and future publications in this group only.')
        :t('本机客户端可读取默认个人空间的当前记录，包含产品与开发两个范围。','This device can read current records in your default personal space, including both product and development scopes.')}</p></>}
    {state==='approved'?<p role="status">{t('已授权。请回到终端查看配置路径和首次读取结果。','Approved. Return to the terminal for your profile and first read.')}</p>
      :state==='cancelled'?<p role="status">{t('已取消。可继续使用本机库。','Cancelled. Continue using your local library.')}</p>
      :state==='failed'?<p role="alert">{t('未能核实结果。请检查客户端授权后重新发起。','Check Clients before starting again.')}</p>
      :expired?<p role="alert">{t('请求已过期，请回到终端重新连接。','Expired. Start again from your terminal.')}</p>
      :<>
        {!space && <p role="alert">{t('此账号尚无设备连接权限。请核对账号和空间，获准后重新发起。','Check account and space access, then try again when permitted.')}</p>}
        <p>{t('仅确认刚在自己电脑上发起的请求。不会上传本机库或更改本机默认配置。','Only approve a request you just started on this computer. Your local library and defaults stay unchanged.')}</p>
        <div className="review-actions">
          <button disabled={state==='sending'} onClick={()=>act('cancel')}>{t('取消','Cancel')}</button>
          {space && <button className="primary" disabled={state==='sending'} onClick={()=>act('approve')}>{t('确认只读连接','Confirm read-only access')}</button>}
        </div>
      </>}
    {space?<a href={'/app/#/w/'+encodeURIComponent(user.workspace_id)+'/'+space.space+'/clients'} onClick={e=>{
      e.preventDefault(); location.replace(e.currentTarget.href); location.reload()
    }}>{t('查看客户端','View clients')}</a>
      :group && <Link to={'/join/'+workspace+'/'+group}>{t('查看原组邀请','View original invitation')}</Link>}
  </main>
}
