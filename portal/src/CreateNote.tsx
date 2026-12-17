import {useEffect, useRef, useState} from 'react'
import {ApiError, type PanelProps} from './api'

type Props = Pick<PanelProps,'t'|'request'|'space'> & {
  previous?:{title:string;body:string;version:number}
  path:string; close:()=>void; saved:()=>void; denied:(e:unknown)=>void
}

export function CreateNote({previous,path,space,t,request,close,saved,denied}:Props) {
  const ref = useRef<HTMLDialogElement>(null)
  const [title,setTitle] = useState(previous?.title ?? '')
  const [body,setBody] = useState(previous?.body ?? '')
  const [busy,setBusy] = useState(false)
  const [unknown,setUnknown] = useState(false)
  const [invalid,setInvalid] = useState(false)
  const [id,newId] = useState(()=>crypto.randomUUID())
  useEffect(()=>{
    const dialog=ref.current!
    dialog.showModal()
    return ()=>dialog.close()
  },[])
  // A lost response may mean the note exists. Retry the exact same operation.
  async function save() {
    if (busy || !title.trim() || !body.trim()) return
    setBusy(true)
    setInvalid(false)
    try {
      const result=await request<{id:string}>(path,{method:'POST',
        body:JSON.stringify({title:title.trim(),body:body.trim(),...(previous
          ? {action:'correct',expected_version:previous.version,
            expected_body_length:Array.from(previous.body).length,reason:'Owner correction'}
          : {request_id:id})})})
      if (!result.id) throw Error()
      saved()
    } catch(e) {
      if (previous && e instanceof ApiError && e.status===409) return denied(e)
      if (e instanceof ApiError && [401,403,404,412].includes(e.status)) return denied(e)
      if (e instanceof ApiError && e.status===400 && !unknown) {
        newId(crypto.randomUUID())
        setInvalid(true)
      } else setUnknown(true)
    } finally { setBusy(false) }
  }
  return <dialog className="mem-dialog" ref={ref} aria-labelledby="note-title"
    onCancel={e=>{e.preventDefault();if (!busy) close()}}>
    <form onSubmit={e=>{e.preventDefault();void save()}}>
      <h2 id="note-title">{previous?t('更正个人记忆','Correct private memory')+' · v'+previous.version:t('新建个人记忆','New private memory')}</h2>
      <p>{space.name} · {space.personal_clients?t('已授权的个人设备可读取当前版本。保存不会改变已发布的副本。','Paired devices can read the current version. Saving leaves published copies unchanged.'):t('仅自己可见，保存后不会自动发布。','Private. Saving does not publish to a group.')}</p>
      <label>{t('标题','Title')}<input required maxLength={240} readOnly={busy||unknown} value={title} onChange={e=>setTitle(e.target.value)}/></label>
      <label>{t('正文','Body')}<textarea required rows={6} maxLength={400000} readOnly={busy||unknown} value={body} onChange={e=>setBody(e.target.value)}/></label>
      {invalid && <p role="alert">{t('请检查标题和正文。','Check the title and body.')}</p>}
      {unknown && <p role="alert">{t('保存结果未确认。重试会使用同一请求。','Save not confirmed. Retry uses the same request.')}</p>}
      <div className="mem-actions">
        <button type="button" disabled={busy} onClick={close}>{t('取消','Cancel')}</button>
        <button className="mem-primary" disabled={busy||!title.trim()||!body.trim()}>{busy?t('保存中…','Saving…'):unknown?t('重试','Retry'):t('保存','Save')}</button>
      </div>
    </form>
  </dialog>
}
