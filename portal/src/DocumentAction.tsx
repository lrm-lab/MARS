import {useEffect,useImperativeHandle,useRef,useState,type Ref} from 'react'
import {ApiError, type PanelProps} from './api'
import {root, type Document, type Key, type Target} from './documents-data'
import DocumentFile,{type Preview} from './DocumentFile'
import {uuid} from './launch'
import {ArrowRight,Trash2} from 'lucide-react'

export type ActionHandle={requestCancel:()=>void}
type Props=PanelProps & {
  ref:Ref<ActionHandle>
  doc?:Document; cite?:{target:Target;memory:Key}; withdraw?:boolean
  done:(key:Key)=>void; cancel:()=>void; fail:(error:unknown)=>void; lock:(value:boolean)=>void; recover:(value:boolean)=>void
}
type Result=Key & {action?:string; confirmation?:string;title?:string}

export default function DocumentAction({ref,space,t,request,doc,cite,withdraw,done,cancel,fail,lock,recover}:Props) {
  const [original]=useState(()=>({
    title:doc?.title ?? '',
    body:doc && !cite && !withdraw ? doc.paragraphs.map(p=>p.text).join('\n') : ''
  }))
  const [title,setTitle]=useState(original.title)
  const [body,setBody]=useState(original.body)
  const [preview,show]=useState<Preview>()
  const priorTitle=useRef(original.title)
  const [reading,read]=useState(false)
  const [confirmation,confirm]=useState<string>()
  const [state,change]=useState<'busy'|'unknown'|'invalid'>()
  const [retry,setRetry]=useState(false)
  const [requestId,renew]=useState(()=>crypto.randomUUID())
  const pending=useRef<AbortController>(null)
  const action=withdraw?'withdraw':cite?'cite':doc?'correct':'create'
  const edit=!cite && !withdraw
  const locked=reading || state==='busy' || state==='unknown'
  const bytes=new TextEncoder().encode(body).length
  const ready=!reading && (!edit || ((!doc?.pdf || preview) && title.trim() && body.trim() && bytes<=262144))
  const missing=preview?.pdf_proof?body.split('\n').flatMap((line,i)=>line?[]:[i+1]):[]
  const button=useRef<HTMLButtonElement>(null)
  useEffect(()=>()=>pending.current?.abort(),[])
  useEffect(()=>{if (confirmation)button.current?.focus()},[confirmation])

  const prompt=useRef<HTMLDialogElement>(null)
  const dirty=edit && !retry && (!!preview || title!==original.title || body!==original.body)
  // Guard only explicit exits. Losing access or hiding the tab unmounts
  // the editor and its dialog immediately, without a navigation blocker.
  function requestCancel() {
    if(pending.current)return
    if(dirty)prompt.current?.showModal()
    else cancel()
  }
  useImperativeHandle(ref,()=>({requestCancel}))

  async function submit() {
    if (pending.current || prompt.current?.open || !ready) return
    const active=pending.current=new AbortController()
    change('busy')
    lock(true)
    const payload={
      request_id:requestId,
      ...(doc && {action,expected_version:doc.version}),
      ...(edit && {title:title.trim(),body}),
      ...(preview?.pdf_proof && {pdf_proof:preview.pdf_proof}),
      ...(cite && {paragraph:cite.target.paragraph,memory:cite.memory.id,memory_version:cite.memory.version}),
      ...(confirmation && {confirmation})
    }
    try {
      const result=await request<Result>(root(space.space)+'/documents'+(doc?'/'+doc.id:''),{
        method:'POST',body:JSON.stringify(payload),signal:AbortSignal.any([active.signal,AbortSignal.timeout(15000)])})
      if(active.signal.aborted)return
      if(!uuid.test(result.id) || (doc && result.id!==doc.id) ||
          result.version!==(doc ? doc.version+Number(action==='correct') : 1)) throw Error()
      if(withdraw && !confirmation) {
        if(!result.confirmation || result.title!==doc?.title)throw new ApiError(409)
        confirm(result.confirmation)
        change(undefined)
      } else {
        if(result.action!==action)throw Error()
        done({id:result.id,version:result.version})
      }
    } catch(e) {
      if(active.signal.aborted)return
      if(e instanceof ApiError && [401,403,404,409,412].includes(e.status))fail(e)
      else if(e instanceof ApiError && [400,413,422].includes(e.status) && state!=='unknown') {
        if(!edit)fail(e)
        else {change('invalid');renew(crypto.randomUUID())}
      } else if(withdraw && !confirmation) {
        // A failed preview never authorizes the second step.
        fail(e)
      } else {
        // A committed edit or withdrawal can make the old version unreadable.
        // Keep the same request for explicit retry without redisplaying it.
        recover(true)
        setRetry(true)
        change('unknown')
      }
    } finally {
      pending.current=null
      if(!active.signal.aborted)lock(false)
    }
  }

  return <>
  <form className="doc-action" onSubmit={e=>{e.preventDefault(); void submit()}}>
    {edit && !retry && <>
      <p className="doc-draft">{t('切换标签页或刷新会清除未保存的内容。','Switching tabs or refreshing clears unsaved changes.')}</p>
      <DocumentFile {...{space,request,t,fail}} disabled={locked || !!preview || body!==original.body} change={read} load={(name,value)=>{
        priorTitle.current=title
        show(value);setTitle(title===original.title?name.slice(0,240):title);setBody(value.body)
      }}/>
      {preview && <button type="button" disabled={locked} onClick={()=>{
        show(undefined);setTitle(priorTitle.current);setBody(original.body)
      }}>{t('放弃此次导入','Discard import')}</button>}
      {reading && <p role="status">{t('正在读取文件…','Reading file…')}</p>}
      {doc?.pdf && !preview && <p>{t('请重新选择文件以更正此版本。','Choose a replacement file to revise this version.')}</p>}
      {preview?.pdf_proof && <p>{t('PDF 提取文本，共 '+preview.pages+' 页，'+preview.empty+' 页未提取到文字。',
        'Extracted PDF text · '+preview.pages+' pages · '+preview.empty+' without text.')}</p>}
      {missing.length>0 && <p role="status">{t('未提取到文字的页码为 '+missing.join('、')+'。扫描页请先做文字识别。',
        'No text on pages '+missing.join(', ')+'. Run OCR on scanned pages.')}</p>}
      <label>{t('资料标题','Document title')}
        <input autoFocus required maxLength={240} readOnly={locked} value={title} onChange={e=>setTitle(e.target.value)}/></label>
      <label>{preview?.pdf_proof || doc?.pdf && !preview?t('核对提取文本','Review extracted text'):t('粘贴纯文本','Paste plain text')}
        <textarea required rows={10} readOnly={locked || !!preview?.pdf_proof || !!doc?.pdf && !preview} value={body} onChange={e=>setBody(e.target.value)}/></label>
      <div className="doc-meta"><span>{preview?.pdf_proof || doc?.pdf && !preview?t('每行对应原文件一页。','One line per page.'):t('每行一段，空行也计入段号。','One paragraph per line, including blank lines.')}</span>
        <span role={bytes>262144?'alert':undefined}>{bytes.toLocaleString()} / 262,144 {t('字节','bytes')}</span></div>
      {doc && <p>{t('保存新版本后，指向旧版本的引用将失效。','Saving a new version invalidates earlier references.')}</p>}
    </>}
    {withdraw && !retry && <p role="alert">{confirmation ?
      t('确认撤回这份资料？它将从列表和搜索中移除，已有引用将失效。','Withdraw this document? It will leave the library and search results. Existing references will expire.') :
      t('先核对当前版本，再确认撤回。','Check the current version before confirming withdrawal.')}</p>}
    {state==='unknown' && <p role="alert">{t('结果未确认。重试将使用同一个请求。','Result unknown. Retry uses the same request.')}</p>}
    {state==='invalid' && <p role="alert">{t('请检查标题和正文长度。','Check the title and text length.')}</p>}
    <div className="doc-tools">
      <button type="button" disabled={state==='busy'} onClick={requestCancel}>{t('取消','Cancel')}</button>
      <button ref={button} className="primary" disabled={!ready || state==='busy'}>
        {withdraw?<Trash2 size={16}/>:<ArrowRight size={16}/>}
        {state==='busy'?t('处理中…','Working…'):state==='unknown'?t('重试','Retry'):
          withdraw?(confirmation?t('确认撤回','Confirm withdrawal'):t('核对撤回','Review withdrawal')):
          cite?t('确认引用','Confirm reference'):doc?t('保存新版本','Save new version'):t('保存资料','Save document')}
      </button>
    </div>
  </form>
  {dirty && <dialog className="mem-dialog doc-discard" ref={prompt} aria-labelledby="doc-discard-title" aria-describedby="doc-discard-note">
    <h2 id="doc-discard-title">{t('放弃未保存的更改？','Discard unsaved changes?')}</h2>
    <p id="doc-discard-note">{t('放弃后无法恢复本次编辑的内容。','You won’t be able to recover these edits.')}</p>
    <div className="doc-tools">
      <button type="button" className="primary" onClick={()=>prompt.current?.close()}>{t('继续编辑','Keep editing')}</button>
      <button type="button" onClick={cancel}>{t('放弃更改','Discard changes')}</button>
    </div>
  </dialog>}
  </>
}
