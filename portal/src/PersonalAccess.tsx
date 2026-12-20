import {useEffect, useState} from 'react'
import {useMutation, useQuery} from '@tanstack/react-query'
import {CheckCircle2, ShieldCheck} from 'lucide-react'
import {ApiError, getJSON, spacesPath, type PanelProps, type Space, type Translate, type User} from './api'
import {uuid} from './launch'
import './access.css'

type Grants = {
  space:string
  expires_at:number
  revision:string
  items:{agent:string;scope:'product'|'development';state:'pending'|'connected'|'expired'|'revoked';permissions:string[]}[]
}

function validate(data:Grants, space:string) {
  if (data.space!==space || !data.revision || typeof data.revision!=='string' || !Number.isSafeInteger(data.expires_at)
    || data.items.length!==2 || new Set(data.items.map(x=>x.scope)).size!==2
    || new Set(data.items.map(x=>x.agent)).size!==2 || data.items.some(x=>
      !uuid.test(x.agent) || !['product','development'].includes(x.scope)
      || !['pending','connected','expired','revoked'].includes(x.state)
      || [...x.permissions].sort().join(',')!=='read,remember,revise,search')) throw Error()
  return data
}

function Retry({t,error}:{t:Translate;error:unknown}) {
  const code=error instanceof ApiError ? error.status : 0
  return <div className="access-retry" role="alert">
    <p>{code===409?t('授权已变化，请刷新查看最新状态。','Access changed. Refresh before reviewing again.')
      :code===404?t('无法访问授权。请核对本人空间和开放时段。','Check that this is your space and access is available.')
      :t('未能确认结果。请刷新核对后再操作。','Result unknown. Refresh and check before retrying.')}</p>
    <button onClick={()=>location.reload()}>{t('刷新核对','Refresh status')}</button>
  </div>
}

export function DefaultSpace({items,revision,user,t,done,fail}:{
  items:Space[];revision:string;user:User;t:Translate;done:()=>void;fail:(err:ApiError)=>void
}) {
  const [choice,choose]=useState('')
  const spaces=items.filter(x=>x.owner && x.kind==='user' && uuid.test(x.space))
  const save=useMutation({mutationFn:async()=>{
    if (!revision || !spaces.some(s=>s.space===choice)) throw Error()
    const result=await getJSON<{items:Space[];default_space:string;needs_default:boolean}>(spacesPath+'/'+choice+'/default',
      {method:'POST',body:JSON.stringify({revision})},user)
    if(result.default_space!==choice || result.needs_default!==false ||
      !result.items.some(s=>s.space===choice && s.kind==='user' && s.owner && s.is_default)) throw Error()
  },onSuccess:done,onError:e=>{if(e instanceof ApiError && [401,403,412].includes(e.status)) fail(e)}})
  return <main className="access-choice">
    <h1>{t('选择默认个人空间','Choose your default personal space')}</h1>
    <p>{t('登录后直接打开这个空间。Agent 授权需要单独确认。','Open this space after sign-in. Agent access needs separate approval.')}</p>
    {save.isError || !spaces.length || !revision ? <Retry error={save.error} t={t}/> :
      <form onSubmit={e=>{e.preventDefault();if(choice && !save.isPending) save.mutate()}}>
        {spaces.map(s=><label key={s.space}><input type="radio" name="default" checked={s.space===choice}
          onChange={()=>choose(s.space)} disabled={save.isPending}/><span>{s.name}<small>{s.space}</small></span></label>)}
        <button className="primary" disabled={!choice || save.isPending}>{t('设为默认空间','Set default space')}</button>
      </form>}
  </main>
}

export function PersonalAccess({user,space,t,request}:PanelProps) {
  const path=spacesPath+'/'+space.space+'/dm-agents'
  const [now,setNow]=useState(Date.now)
  const [removing,remove]=useState<string>()
  const view=useQuery({
    queryKey:['dm-agents',user.workspace_id,user.sub,space.space],
    queryFn:async({signal})=>validate(await request<Grants>(path,{signal,cache:'no-store'}),space.space),
    retry:false,gcTime:0,refetchOnWindowFocus:false,refetchOnReconnect:false
  })
  const expiry=view.data?.expires_at
  useEffect(()=>{
    if (!expiry || now>=expiry*1000) return
    const id=setTimeout(()=>setNow(Date.now()),Math.min(2147483647,Math.max(0,expiry*1000-Date.now())))
    return ()=>clearTimeout(id)
  },[expiry,now])
  const save=useMutation({mutationFn:async({current,agent}:{current:Grants;agent?:string})=>{
    if (Date.now()>=current.expires_at*1000) throw Error()
    const body={action:agent?'revoke':'confirm',agent,revision:current.revision}
    const next=validate(await request<Grants>(path,{method:'POST',body:JSON.stringify(body)}),space.space)
    for(const prev of current.items){
      const expected=agent ? (prev.agent===agent?'revoked':prev.state) : prev.state==='pending'?'connected':prev.state
      if(!next.items.some(x=>x.agent===prev.agent && x.scope===prev.scope && x.state===expected)) throw Error()
    }
    return next
  },onSuccess:async()=>{remove(undefined); await view.refetch()}})
  if(view.isError || save.isError) return <Retry t={t} error={view.error || save.error}/>
  if(!view.data || view.isFetching) return <p role="status">{t('正在核对授权…','Checking access…')}</p>
  const current=view.data
  const expired=now>=current.expires_at*1000
  const pending=!expired && current.items.some(i=>i.state==='pending')
  const state={
    pending:t('待确认','Pending'),connected:t('已连接','Connected'),
    revoked:t('已撤回','Revoked'),expired:t('已过期','Expired')
  }
  return <section className="agent-flow personal-agents">
    <h2><ShieldCheck size={20}/>{pending?t('确认个人空间授权','Confirm personal access'):t('个人空间授权','Personal access')}</h2>
    <p>{space.name} · {user.name || user.sub}</p><small>{space.space}</small>
    {space.note_access ? <p className="meta">{t(
      '每个 Agent 可搜索、读取、更正和撤回自己范围内的记录。你也可以在记忆详情里指定 Agent 只读一条手写偏好的当前版本。保存时请明确说「记住」。每次使用仍需核对会话权限。',
      'Agents can search, read, correct and withdraw their own notes. In Details you can grant one Agent read access to a specific personal note version. Say “remember” to save. Each turn requires a valid session.')}</p> :
    <p className="meta">{t('每个 Agent 仅能搜索、读取、更正和撤回自己范围内的当前记录。如需保存，请明确说「记住」并核对结果。每次使用仍需核对会话权限。',
      'Each Agent may search, read, correct and withdraw current records in its own scope. Say “remember” to save. Each turn requires a valid session.')}</p>}
    {current.items.map(i=>{
      const status=expired && i.state!=='revoked'?'expired':i.state
      return <div className="agent-row" key={i.agent}>
        <div><strong>{i.scope==='product'?t('产品 Agent','Product Agent'):t('开发 Agent','Development Agent')}</strong>
          <small>{i.agent}</small></div>
        <span className={'access-tag '+status} role="status">{status==='connected' && <CheckCircle2 size={14}/>}{state[status]}</span>
        {status==='connected' && (removing===i.agent ? <div className="remove-review">
          <p>{t('撤回后，本次开放期间不能重新授权。','You cannot reconnect during this window.')}</p>
          <button disabled={save.isPending} onClick={()=>remove(undefined)}>{t('取消','Cancel')}</button>
          <button className="primary" disabled={save.isPending} onClick={()=>save.mutate({current,agent:i.agent})}>{t('确认撤回','Confirm revocation')}</button>
        </div> : <button disabled={save.isPending} onClick={()=>remove(i.agent)}>{t('撤回授权','Revoke access')}</button>)}
      </div>
    })}
    {pending && <button className="primary" disabled={save.isPending || !!removing} onClick={()=>save.mutate({current})}>
      {t('确认授权待连接的 Agent','Approve pending Agents')}</button>}
    {expired || current.items.some(i=>i.state==='expired') ?
      <p role="alert">{t('授权已到期。请在下次开放时重新确认。','Access expired. Confirm again in the next window.')}</p> :
      <p className="meta">{t('授权截至 ','Access until ')}{new Date(current.expires_at*1000).toLocaleString()}</p>}
  </section>
}
