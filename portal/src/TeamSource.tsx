import {useEffect, useState} from 'react'
import {getJSON, spacesPath, type Translate, type User} from './api'

type Props = {user:User; t:Translate}
type Agent = {agent:string; name:string}
type Group = {space:string; name:string; role:'read'|'write'}
type Choice = 'native'|'mars'
type View = {
  agent:string; revision:number; selected:Choice; active:Choice|null; phase:string
  revoked:boolean; group:Group|null; items:Group[]; nextAfter?:string
}
type Preview = Agent & {group:Group|null; source:Choice; restart:boolean; confirmation:string; revision:number}

export function TeamSource({user,t}:Props) {
  const [agents,setAgents]=useState<Agent[]>()
  const [agent,setAgent]=useState('')
  useEffect(()=>{
    const controller=new AbortController()
    getJSON<{items:Agent[]}>(spacesPath+'?team=agents',{signal:controller.signal},user)
      .then(data=>{if(!controller.signal.aborted) setAgents(data.items)})
      .catch(()=>{if(!controller.signal.aborted) setAgents([])})
    return ()=>controller.abort()
  },[user])
  if(!agents) return <p role="status">{t('核对 Agent 归属…','Checking Agent ownership…')}</p>
  if(!agents.length) return <p role="status">{t('无法核实可管理的 Agent。请先让 Agent 登录 MARS，再刷新。','No verified Agent. Sign the Agent into MARS, then refresh.')}</p>
  return <div className="team-choice">
    <label>{t('选择 Agent','Choose Agent')}
      <select value={agent} onChange={e=>setAgent(e.target.value)}>
        <option value="">{t('请选择','Select…')}</option>
        {agents.map(a=><option key={a.agent} value={a.agent}>{a.name} · {a.agent}</option>)}
      </select>
    </label>
    {agent && <Selection key={agent} user={user} agent={agent} t={t}/>}
  </div>
}

function Selection({user,agent,t}:Props & {agent:string}) {
  const [view,setView]=useState<View>()
  const [failed,setFailed]=useState(false)
  const [busy,setBusy]=useState(false)
  const [selected,select]=useState<Choice>('native')
  const [space,choose]=useState('')
  const [preview,review]=useState<Preview>()
  const path=spacesPath+'?team='+encodeURIComponent(agent)
  const name=(choice:Choice|null)=>choice==='mars'?'MARS':choice==='native'?t('CoForge 原生','CoForge native'):t('未知','Unknown')
  const phase:Record<string,string>={
    effective:t('已生效','Active'),restart_required:t('等待重启','Restart pending'),
    failed:t('启动失败，请检查宿主后重试','Startup failed. Check the host and retry.'),
    paused:t('暂停使用','Paused'),unconfirmed:t('宿主尚未确认','Awaiting host confirmation')
  }
  function clear() {
    setFailed(true)
    review(undefined)
    setView(undefined)
    choose('')
  }
  function apply(data:View) {
    if(data.agent!==agent) throw Error()
    setView(data)
    select(data.selected)
    choose(data.group?.space || '')
    review(undefined)
  }
  useEffect(()=>{
    const controller=new AbortController()
    getJSON<View>(path,{signal:controller.signal},user)
      .then(data=>{if(!controller.signal.aborted) apply(data)})
      .catch(()=>{if(!controller.signal.aborted) clear()})
    window.addEventListener('offline',clear)
    return ()=>{controller.abort(); window.removeEventListener('offline',clear)}
  },[path,user])
  if(failed) return <div role="alert">
    <p>{t('连接、权限或配置有变化，无法确认当前状态。请重新加载。','Connection, access or settings changed. Reload to verify the current state.')}</p>
    <button onClick={()=>location.reload()}>{t('重新加载','Reload')}</button>
  </div>
  if(!view) return <p role="status">{t('正在核对小组…','Checking groups…')}</p>
  const current=view
  async function more() {
    setBusy(true)
    try {
      const next=await getJSON<View>(path+'&after='+encodeURIComponent(current.nextAfter!),{},user)
      if(next.agent!==agent || next.revision!==current.revision) throw Error()
      setView({...next,items:[...current.items,...next.items]})
    } catch {clear()} finally {setBusy(false)}
  }
  async function save() {
    setBusy(true)
    try {
      const body={source:selected,space:selected==='mars'?space:null,revision:current.revision,
        confirmation:preview?.confirmation}
      const init={method:'POST',body:JSON.stringify(body)}
      if(preview) apply(await getJSON<View>(path,init,user))
      else {
        const check=await getJSON<Preview>(path,init,user)
        if(check.agent!==agent || check.source!==selected || (check.group?.space??null)!==body.space ||
          !check.confirmation || check.revision!==current.revision) throw Error()
        review(check)
      }
    } catch {clear()} finally {setBusy(false)}
  }
  const groups=current.group && !current.items.some(g=>g.space===current.group?.space)
    ? [current.group,...current.items] : current.items
  return <>
    <div role="status" className="team-evidence">
      <strong>{t('团队检索范围','Team search scope')}</strong>
      <p>{t('工作区','Workspace')} · {user.workspace_id}<br/>Agent · {agent}</p>
      <p>{t('设置版本','Settings revision')} · {current.revision}</p>
      <p>{t('已选来源','Selected')} · {name(current.selected)} {current.group?.name}</p>
      <p>{t('宿主生效来源','Active on host')} · {name(current.active)} · {phase[current.phase] || t('未验证','Unverified')}</p>
      {current.group && <p>{t('所选组 ID','Selected group ID')} · {current.group.space}</p>}
      {current.phase!=='effective' && <p>{t('尚未确认宿主按这份设置检索。保存偏好不会接管读写。','The host has not confirmed this search setting. Saving a preference does not route reads or writes.')}</p>}
      {current.phase==='effective' && <p>{t('宿主已确认本版团队检索来源。','Host confirmed the team search source for this revision.')}</p>}
      <p>{t('频道范围和写入去向未核实。此页不切换频道，也不改变写入去向。','Channel scope and write destination are unverified. This page changes neither.')}</p>
      {current.revoked && <p>{t('原小组授权已失效，请重新选择。','Group access expired. Choose again.')}</p>}
    </div>
    {!preview && <button type="button" disabled={busy} onClick={async()=>{
      setBusy(true)
      try { apply(await getJSON<View>(path,{cache:'no-store'},user)) }
      catch { clear() } finally { setBusy(false) }
    }}>{t('重新核对宿主状态','Recheck host status')}</button>}
    <label><input type="checkbox"  checked={selected==='mars'} disabled={busy || !!preview}
      onChange={e=>{select(e.target.checked?'mars':'native');choose('')}}/>
      {t('使用 MARS 团队记忆','Use MARS team memory')}</label>
    {selected==='mars' && <>
      <label>{t('获准小组','Authorized group')}
        <select value={space} disabled={busy || !!preview} onChange={e=>choose(e.target.value)}>
          <option value="">{t('请选择小组','Choose a group')}</option>
          {groups.map(g=><option key={g.space} value={g.space}>{g.name} · {g.space}</option>)}
        </select>
      </label>
      {!groups.length && <p>{t('你和普通 Agent 暂无共同获准的小组。','You and the Agent share no authorized group.')}</p>}
      {current.nextAfter && !preview && <button disabled={busy} onClick={more}>{t('加载更多小组','Load more groups')}</button>}
    </>}
    {preview && <div role="status">
      <p>{preview.name} · {preview.agent} → {name(preview.source)}</p>
      {preview.group && <p>{preview.group.name} · {preview.group.space}</p>}
      {preview.restart && <strong>{t('需要重启此 CoForge Agent','This CoForge Agent needs a restart')}</strong>}
      <p>{t('仅保存团队来源。私库和成员授权保持不变。','Only the team preference changes. Private memory and grants stay unchanged.')}</p>
      <button disabled={busy} onClick={()=>review(undefined)}>{t('取消','Cancel')}</button>
    </div>}
    <button className="primary" onClick={save} disabled={busy || (selected==='mars' && !space)}>
      {preview?t('确认保存','Confirm selection'):t('预览变更','Review change')}
    </button>
  </>
}
