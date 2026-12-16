import {useEffect,useRef,useState} from 'react'
import {Plus} from 'lucide-react'
import {ApiError,getJSON,spacesPath,type Space,type User,type Translate} from './api'

type Props = {
  user:User; items:Space[]; t:Translate
  invalidate:(e:ApiError)=>void; created:(items:Space[],space:Space)=>void
}

export default function CreateSpace(props:Props) {
  const [open,setOpen] = useState(false)
  return <>
    <button className="new-space" onClick={()=>setOpen(true)}><Plus size={16} aria-hidden/>
      {props.t('新建空间','New space')}</button>
    {open && <Editor {...props} close={()=>setOpen(false)}/>}
  </>
}

function Editor({user,items,t,invalidate,created,close}:Props & {close:()=>void}) {
  const ref = useRef<HTMLDialogElement>(null)
  const [scope] = useState(()=>new AbortController())
  const [name,setName] = useState('')
  const [kind,setKind] = useState<Space['kind']>('user')
  const [busy,setBusy] = useState(false)
  const [failed,setFailed] = useState(false)
  const existing = items.find(s=>s.owner && s.name===name.trim())
  const conflict = existing && existing.kind!==kind
  useEffect(()=>{
    const dialog = ref.current!
    dialog.showModal()
    return ()=>{scope.abort();dialog.close()}
  },[scope])

  async function save() {
    if (!name.trim() || conflict || busy) return
    const data = {name:name.trim(),kind}
    const {signal} = scope
    setBusy(true)
    setFailed(false)
    try {
      const receipt = await getJSON<Pick<Space,'space'|'name'|'kind'>>(spacesPath,
        {method:'POST',body:JSON.stringify(data),signal},user)
      if (!receipt.space || receipt.name!==data.name || receipt.kind!==kind) throw Error()
      // The create receipt does not include ownership or capabilities.
      const list = await getJSON<{items:Space[]}>(spacesPath,{signal},user)
      const saved = list.items.find(s=>s.space===receipt.space && s.kind===kind && s.name===data.name && s.owner)
      if (!saved) throw Error()
      signal.throwIfAborted()
      close()
      created(list.items,saved)
    } catch(e) {
      if (signal.aborted) return
      if (e instanceof ApiError && [401,403,412].includes(e.status)) return invalidate(e)
      setFailed(true)
      setBusy(false)
    }
  }
  return <dialog ref={ref} className="review space-dialog" aria-labelledby="space-title"
    onCancel={e=>{e.preventDefault();if(!busy)close()}}>
    <form onSubmit={e=>{e.preventDefault();void save()}}>
      <h2 id="space-title">{t('新建空间','New space')}</h2>
      <p className="meta">{user.name || user.sub} · {user.workspace_slug || user.workspace_id}</p>
      <label>{t('空间名称','Space name')}
        <input autoFocus required maxLength={80} disabled={busy} value={name} onChange={e=>setName(e.target.value)}/>
      </label>
      <label>{t('空间类型','Space type')}
        <select disabled={busy} value={kind} onChange={e=>setKind(e.target.value as Space['kind'])}>
          <option value="user">{t('个人空间','Personal')}</option>
          <option value="shared">{t('协作小组','Shared group')}</option>
        </select>
      </label>
      <p className="meta">{kind==='user'?t('只有你能查看个人记忆。','Only you can view your private notes.')
        :t('创建后可添加成员。个人记忆需要另行发布。','Add members after creation. Private notes stay private until you publish.')}</p>
      {conflict && <p role="alert">{t('其他类型的空间已使用此名称。','Another space type already uses this name.')}</p>}
      {failed && <p role="alert">{t('未能确认创建结果，请刷新核对或按原名称重试。','Creation unconfirmed. Reload or retry with the same name.')}</p>}
      <div className="review-actions">
        <button type="button" disabled={busy} onClick={close}>{t('取消','Cancel')}</button>
        <button className="primary" disabled={!name.trim()||busy||conflict}>{busy?t('保存中…','Saving…')
          :existing && !conflict?t('打开已有空间','Open existing space'):t('创建','Create')}</button>
      </div>
    </form>
  </dialog>
}
