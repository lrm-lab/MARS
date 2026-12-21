import {useEffect,useLayoutEffect,useRef,useState} from 'react'
import {ArrowLeft,BookMarked,ChevronRight,FileText,Plus,Search,SquarePen,Trash2} from 'lucide-react'
import {ApiError,type PanelProps,type User} from './api'
import {useReturnPosition} from './ReturnPosition'
import {citationKey} from './ReferenceLink'
import {capability,readView,start,type Key,type Target,type Snapshot,type View} from './documents-data'
import DocumentAction,{type ActionHandle} from './DocumentAction'
import DocumentLookup from './DocumentLookup'
import './documents.css'

const home:View={kind:'list',...start}
type Frame={view:View; y:number; chunk:number; focus?:string}
type Props=PanelProps & {denySpace:(user:User,id:string)=>void}
const rowKey=(r:Target)=>[r.id,r.version,r.paragraph].join('-')

export default function Documents(props:Props) {
  const {t,user,space,request,denySpace}=props
  const positions=useReturnPosition()
  const [view,select]=useState<View>(()=>{
    const memory=positions.get(citationKey) as Key|undefined
    return memory?{kind:'refs',memory}:home
  })
  const [data,setData]=useState<Snapshot>()
  const [error,setError]=useState<number>()
  const [message,notice]=useState<'saved'|'cited'|'withdrawn'>()
  const [input,edit]=useState('')
  const [uncertain,recover]=useState(false)
  const [locked,lock]=useState(false)
  const [chunk,showChunk]=useState(0)
  const action=useRef<ActionHandle>(null)
  const active=useRef<AbortController>(null)
  const stack=useRef<Frame[]>([])
  const restore=useRef<Frame>(null)
  const panel=useRef<HTMLElement>(null)
  const field=useRef<HTMLInputElement>(null)
  const canWrite=space.role==='write'
  useLayoutEffect(()=>{positions.delete(citationKey)},[positions])

  function go(next:View,mode:'push'|'replace'|'reset'|'back'='push') {
    active.current?.abort()
    if(mode==='push')stack.current.push({view,chunk,y:window.scrollY,focus:(document.activeElement as HTMLElement)?.dataset.return})
    if(mode==='reset')stack.current=[]
    if(mode!=='back')restore.current=null
    recover(false); notice(undefined); setError(undefined); setData(undefined)
    edit('q' in next?next.q:'')
    showChunk(restore.current?.chunk ?? (next.kind==='read' && !next.memory?Math.floor((next.target.paragraph-1)/50):0))
    select({...next})
  }
  function requestBack() {
    if(action.current)action.current.requestCancel()
    else back()
  }
  function back() {
    if(locked)return
    const previous=stack.current.pop()
    restore.current=previous ?? null
    go(previous?.view ?? home,'back')
  }
  function fail(e:unknown) {
    active.current?.abort()
    stack.current=[]; restore.current=null
    setData(undefined);notice(undefined);edit('');lock(false);recover(false)
    setError(e instanceof ApiError?e.status:0)
  }
  useEffect(()=>{
    async function load(){
      active.current?.abort()
      const controller=active.current=new AbortController()
      const signal=AbortSignal.any([controller.signal,AbortSignal.timeout(15000)])
      try {
        const result=await readView(props,view,signal)
        signal.throwIfAborted()
        setData(result)
      }catch(e){
        if(controller.signal.aborted)return
        fail(e)
      }
    }
    // A failed document does not imply loss of the whole space. Keep the
    // account and space checks live even on an error or a lost write receipt.
    if(error!==undefined || uncertain || locked) {
      const verify=async()=>{
        active.current?.abort()
        const probe=active.current=new AbortController()
        try {
          const count=await capability(props,AbortSignal.any([probe.signal,AbortSignal.timeout(8000)]))
          if(!probe.signal.aborted && count===null && uncertain)fail(new Error())
        } catch(e) {
          if(!probe.signal.aborted && e instanceof ApiError && e.status===404)denySpace(user,space.space)
        }
      }
      if(error===404)void verify()
      const timer=setInterval(verify,30000)
      window.addEventListener('focus',verify)
      return ()=>{active.current?.abort();clearInterval(timer);window.removeEventListener('focus',verify)}
    }
    const offline=()=>fail(new Error())
    void load()
    const interval=setInterval(load,30000)
    window.addEventListener('focus',load)
    window.addEventListener('offline',offline)
    return ()=>{active.current?.abort();clearInterval(interval);window.removeEventListener('focus',load);window.removeEventListener('offline',offline)}
  },[view,user,space,request,denySpace,error,locked,uncertain])

  useLayoutEffect(()=>{
    if(!data)return
    const previous=restore.current
    restore.current=null
    const target=previous?.focus && Array.from(panel.current?.querySelectorAll<HTMLElement>('[data-return]') ?? [])
      .find(el=>el.dataset.return===previous.focus)
    if(target){
      target.focus({preventScroll:true})
      window.scrollTo(0,previous.y)
    } else if(view.kind!=='edit') {
      const node=panel.current?.querySelector<HTMLElement>('.doc-line[aria-current=true]') ??
        panel.current?.querySelector<HTMLElement>('.doc-line') ?? panel.current?.querySelector<HTMLElement>('h2')
      node?.focus({preventScroll:true})
      if(view.kind!=='list' || window.scrollY>100)node?.scrollIntoView({block:'center'})
    }
  },[view,!!data,chunk])
  useEffect(()=>{
    const listener=(e:KeyboardEvent)=>{
      if(e.isComposing || e.altKey || e.ctrlKey || e.metaKey || document.querySelector('dialog[open]'))return
      if(e.key==='Escape' && view.kind!=='list' && !locked){e.preventDefault();requestBack()}
      if(e.key==='/' && field.current && !(e.target as HTMLElement)?.closest('input,textarea')){
        e.preventDefault();field.current.focus()
      }
    }
    window.addEventListener('keydown',listener)
    return ()=>window.removeEventListener('keydown',listener)
  },[view,locked])

  if(error!==undefined)return <section role="alert" className="docs">
    <h2>{[409,404].includes(error)?t('资料、记忆或引用已失效','Document, memory or reference unavailable')
      :t('无法核对资料，请重试','Could not verify documents. Please retry.')}</h2>
    <button onClick={()=>go(home,'reset')}><ArrowLeft size={16}/>{t('重新加载资料库','Reload library')}</button>
  </section>
  if(!data)return <p role="status">{t('正在核对个人资料…','Checking your library…')}</p>
  if(data.unavailable)return <p role="status">{t('此空间暂未提供个人资料库。','The personal library is unavailable in this space.')}</p>
  const {page,doc,choices,memory,refs}=data
  const search=view.kind==='list' || (view.kind==='pick' && !view.memory)
  const result=page ?? choices
  const target='target' in view?view.target:undefined
  const cite=view.kind==='pick' && view.memory ? {target:view.target,memory:view.memory}:undefined
  const original=view.kind==='read' && view.memory
  const title=view.kind==='edit'?(doc?t('更正资料','Edit document'):t('添加资料','Add document')):
    view.kind==='pick'?t('引用到私人记忆','Reference in a memory'):
    view.kind==='refs'?t('资料引用','Document references'):
    view.kind==='withdraw'?t('撤回资料','Withdraw document'):doc?.title
  const part=(n:number)=>doc?.pdf?t('第 '+n+' 页','Page '+n):t('第 '+n+' 段','Paragraph '+n)
  return <section className="docs" ref={panel}>
    {!uncertain && <>
    <div className="doc-tools">
      {view.kind!=='list' && <button onClick={requestBack} disabled={locked}><ArrowLeft size={16}/>{t('返回','Back')}</button>}
      <span className="doc-meta">{t('仅本人可见','Only you')} {page && ' · '+t(page.total_documents+' 份资料',page.total_documents+(page.total_documents===1?' document':' documents'))}</span>
      {view.kind==='list' && <button data-return="lookup" onClick={()=>go({kind:'lookup',q:view.q.length<=160?view.q:''})}>
        <Search size={17}/>{t('联查资料与记忆','Search documents and memories')}</button>}
      {view.kind==='list' && canWrite && <button className="primary doc-add" data-return="add" onClick={()=>go({kind:'edit'})}>
        <Plus size={17}/>{t('添加资料','Add document')}</button>}
    </div>
    {message && <p role="status" className="doc-success">{message==='saved'?t('已保存资料','Document saved'):
      message==='cited'?t('已添加引用','Reference added'):t('已撤回资料','Document withdrawn')}</p>}
    {view.kind==='lookup' && <DocumentLookup t={t} result={view.q===input.trim()?data.evidence:undefined} input={input} edit={edit}
      search={q=>go({kind:'lookup',q},'replace')} open={go}/>}
    {view.kind==='passage' && data.passage && <>
      <h2>{data.passage.title}</h2>
      <div className="doc-meta">{t('私人记忆','Private memory')} · v{data.passage.version} <code>{data.passage.id}</code></div>
      <article className="doc-line" aria-current="true" tabIndex={-1}>
        <span>{part(view.note.paragraph)}</span><p>{data.passage.text}</p>
      </article>
    </>}
    {doc?.pdf && <p className="doc-meta">{t('PDF 提取文本，按原页码排列。未保存原件。','Extracted PDF text in page order. Original file not retained.')}</p>}
    {title && <h2 tabIndex={-1}>{title}</h2>}
    {doc && <div className="doc-meta">{title!==doc.title && <strong>{doc.title}</strong>}<span>v{doc.version}</span>
      <code>{doc.id}</code></div>}
    {view.kind==='pick' && doc && <blockquote>{part(view.target.paragraph)} · {doc.paragraphs[0].text || t('空行','Blank line')}</blockquote>}
    {memory && <section className="doc-note">
      <h3>{memory.title} · v{memory.version}</h3><code>{memory.id}</code>
      <p>{memory.body}</p></section>}
    {search && <form className="doc-find" role="search" onSubmit={e=>{
      e.preventDefault();go({...view,q:input.trim(),offset:0},'replace')
    }}>
      <label><Search size={18}/><input type="search" ref={field} maxLength={400} value={input} onChange={e=>edit(e.target.value)}
        aria-label={view.kind==='list'?t('搜索资料','Search documents'):t('选择记忆','Choose memory')}
        placeholder={view.kind==='list'?t('搜索标题或段落','Find a title or paragraph'):t('搜索私人记忆','Search private memories')}/></label>
      <button>{t('搜索','Search')}</button>
      {view.q && <button type="button" onClick={()=>go({...view,...start},'replace')}>{t('清除','Clear')}</button>}
    </form>}
    {view.kind==='list' && page && <>
      <h2 tabIndex={-1}>{view.q?t('标题和段落匹配','Title and paragraph matches'):t('全部资料','All documents')}</h2>
      {!page.items.length && <div className="doc-empty"><FileText size={30}/><p>{view.q?t('没有匹配的段落或标题。','No matching paragraphs or titles.'):
        page.total_documents?t('本页已无资料。','No documents on this page.'):t('还没有资料。粘贴纯文本后，可以按段查找和引用。','Paste a text document to find and cite individual paragraphs.')}</p></div>}
      {page.items.map(r=><button key={rowKey(r)} className="doc-row" data-return={rowKey(r)}
        onClick={()=>go({kind:'read',target:{id:r.id,version:r.version,paragraph:r.paragraph}})}>
        <FileText size={20}/><span><strong>{r.title}</strong><span>{r.excerpt || t('空行','Blank line')}</span>
          <small>v{r.version} · {part(r.paragraph)} · {r.id.slice(0,8)}</small></span><ChevronRight size={17}/></button>)}
    </>}
    {view.kind==='pick' && choices && <>
      {!choices.items.length && <p>{t('没有可选的私人记忆。','No private memories found.')}</p>}
      {choices.items.map(m=><button key={m.id} className="doc-row" data-return={m.id} onClick={()=>go({...view,memory:{id:m.id,version:m.version}})}>
        <BookMarked size={18}/><span><strong>{m.title}</strong><span>{m.excerpt}</span><small>v{m.version} · {m.id.slice(0,8)}</small></span><ChevronRight size={17}/></button>)}
    </>}
    {search && result && (view.offset>0 || result.next_offset!==null) && <div className="doc-tools">
      <button disabled={!view.offset} onClick={()=>go({...view,offset:Math.max(0,view.offset-10)},'replace')}>{t('上一页','Previous')}</button>
      <span>{view.offset+1}–{view.offset+result.items.length}</span>
      <button disabled={result.next_offset===null} onClick={()=>go({...view,offset:result.next_offset!},'replace')}>{t('下一页','Next')}</button>
    </div>}
    {view.kind==='read' && doc && target && <>
      {!original && canWrite && <div className="doc-tools">
        <button data-return="edit" onClick={()=>go({kind:'edit',target})}><SquarePen size={16}/>{t('更正','Edit')}</button>
        <button data-return="withdraw" onClick={()=>go({kind:'withdraw',target})}><Trash2 size={16}/>{t('撤回','Withdraw')}</button>
      </div>}
      {doc.paragraphs.length>50 && <div className="doc-tools">
        <button disabled={!chunk} onClick={()=>showChunk(chunk-1)}>{t('前 50 段','Previous 50')}</button>
        <button disabled={(chunk+1)*50>=doc.paragraphs.length} onClick={()=>showChunk(chunk+1)}>{t('后 50 段','Next 50')}</button>
      </div>}
      {doc.paragraphs.slice(original?0:chunk*50,original?1:(chunk+1)*50).map(r=><article className="doc-line" tabIndex={-1}
        key={r.paragraph} aria-current={target.paragraph===r.paragraph}>
        <span>{part(r.paragraph)}</span><p>{r.text || <em>{doc.pdf?t('此页未提取到文字','No text extracted on this page'):t('空行','Blank line')}</em>}</p>
        {!original && canWrite && (!doc.pdf || !!r.text.trim()) && <button data-return={'cite-'+r.paragraph} onClick={()=>go({kind:'pick',...start,target:{...target,paragraph:r.paragraph}})}>
          <BookMarked size={16}/>{t('引用','Cite')}</button>}
      </article>)}
    </>}
    {view.kind==='refs' && refs && <>
      {!refs.length && <p>{t('这版记忆暂无引用。','No references for this memory version.')}</p>}
      {refs.map((r,i)=>r.available ?
        <button className="doc-row" key={i} data-return={rowKey(r)} onClick={()=>go({kind:'read',memory:view.memory,
          target:{id:r.id,version:r.version,paragraph:r.paragraph}})}>
          <FileText size={18}/><span><strong>{r.title}</strong><small>v{r.version} · {part(r.paragraph)} · {r.id.slice(0,8)}</small></span>
          {t('核对原段','Open source')}</button> :
        <p key={i} className="doc-expired">{t('引用已失效','Reference expired')}</p>)}
    </>}
    </>}
    {canWrite && (view.kind==='edit' || view.kind==='withdraw' || cite) &&
      <DocumentAction ref={action} {...props} doc={doc} cite={cite} withdraw={view.kind==='withdraw'} cancel={back} fail={fail} lock={lock} recover={recover}
        done={key=>{
          if(cite){go({kind:'refs',memory:cite.memory},'reset');notice('cited')}
          else if(view.kind==='withdraw'){go(home,'reset');notice('withdrawn')}
          else {go({kind:'read',target:{...key,paragraph:1}},'reset');notice('saved')}
        }}/>}
  </section>
}
