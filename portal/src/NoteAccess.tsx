import {useEffect, useState} from 'react'
import {spacesPath, type PanelProps} from './api'
import {uuid} from './launch'

type Choice = {recipient:string; agent:string; label:string; active:boolean}
type View = {space:string; entry:string; version:number; permission:'read'|'correct'
  revision:string; expires_at:number; items:Choice[]}

export function NoteAccess({entry,version,agentNote,request,space,t}:Pick<PanelProps,'request'|'space'|'t'> & {
  entry:string; version:number; agentNote:boolean
}) {
  const [view,setView]=useState<View>()
  const [choice,choose]=useState<Choice>()
  const [busy,working]=useState(false)
  const [failed,fail]=useState(false)
  const url=spacesPath+'/'+space.space+'/dm-agents/'+entry
  const permission=agentNote?'correct':'read'
  useEffect(()=>{
    if(!view) return
    const timer=setTimeout(()=>fail(true),Math.max(0,view.expires_at*1000-Date.now()))
    return ()=>clearTimeout(timer)
  },[view])
  async function load(target?:Choice) {
    working(true)
    try {
      const body=target && view ? JSON.stringify({recipient:target.recipient,version,permission,
        revision:view.revision,action:target.active?'revoke':'allow'}) : undefined
      const next=await request<View>(url,{method:body?'POST':'GET',body})
      if(next.space!==space.space || next.entry!==entry || next.version!==version || next.permission!==permission ||
         !next.revision || !Number.isSafeInteger(next.expires_at) || next.expires_at*1000<=Date.now() ||
         next.items.some(i=>!uuid.test(i.recipient) || !uuid.test(i.agent) || typeof i.active!=='boolean' ||
           (!agentNote && (i.agent!==i.recipient || !['product','development'].includes(i.label)))) ||
         (target && !next.items.some(i=>i.recipient===target.recipient && i.active!==target.active))) throw Error()
      setView(next)
      choose(undefined)
    } catch { fail(true) }
    finally { working(false) }
  }
  if(failed) return <p role="alert">{t('请刷新核对当前正文、版本和授权。','Refresh to check the current text, version and access.')}</p>
  if(!view) return <button disabled={busy} onClick={()=>load()}>{agentNote?t('指定更正设备','Choose a device to correct'):t('指定只读 Agent','Choose a read-only Agent')}</button>
  const name=(i:Choice)=>agentNote?i.label:i.label==='product'?t('产品 Agent','Product Agent'):t('开发 Agent','Development Agent')
  return <section className="note-access">
    <strong>{space.name} · v{version}</strong>
    <p>{agentNote?t('仅允许所选设备更正这条记录一次。原 Agent 可读取更正后的正文。','One correction by the selected device. The original Agent can read the new text.')
      :t('仅允许所选 Agent 搜索和读取上方正文。更正后需重新授权。','The selected Agent can search and read this version only. A change requires new approval.')}</p>
    <small>{t('授权截至 ','Access until ')}{new Date(view.expires_at*1000).toLocaleString()}</small>
    {!view.items.length && <p>{t('暂无可选对象，请先核对个人空间授权。','No recipients. Check personal access first.')}</p>}
    {view.items.filter(i=>!choice || i===choice).map(i=><div key={i.recipient}>
      <strong>{name(i)}</strong> · {i.active?t('已授权','Approved'):t('未授权','No access')}
      <small>{i.recipient}</small>
      {agentNote && <small>{t('原 Agent ','Original Agent ')}{i.agent}</small>}
      {choice ? <>
        <button disabled={busy} onClick={()=>choose(undefined)}>{t('取消','Cancel')}</button>
        <button disabled={busy} onClick={()=>load(i)}>{i.active?t('确认撤销','Confirm revocation'):t('确认授权此版本','Approve this version')}</button>
      </> : <button disabled={busy} onClick={()=>choose(i)}>{i.active?t('撤销','Revoke'):t('核对授权','Review access')}</button>}
    </div>)}
  </section>
}
