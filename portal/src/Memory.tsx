import {PublicationReview,warning} from './PublicationReview'
import {findings} from './disagreements'
import {ReferenceLink} from './ReferenceLink'
import {localInstant} from './localInstant'
import {NoteAccess} from './NoteAccess'
import {useEffect, useLayoutEffect, useMemo, useRef, useState} from 'react'
import {Link, useLocation, useNavigate} from 'react-router'
import {ArrowLeft, ChevronLeft, ChevronRight, FileText, ListFilter, LockKeyhole, Plus, RefreshCw, Search, Send, Users, X} from 'lucide-react'
import {ApiError, spacesPath as root, type PanelProps, type User} from './api'
import {publicationHint, uuid} from './launch'
import {CreateNote} from './CreateNote'
import Publish from './Publish'
import OwnerHistory from './OwnerHistory'
import {limit, readResults, type Results, type Entry, type Target} from './memory-data'
import {day, empty, entities, facets, MemoryFilters, sourceLabel, stamp} from './MemoryFilters'
import './memory.css'

export const supportsEntry = true
type Props = PanelProps & {links:string[]; refresh:()=>void; denyGroup?:(user:User,id:string)=>void}
const status = (error:unknown)=>(error as {status?:number})?.status
const suffix = (id:string,revision:number)=>'?entry='+id+'&revision='+revision

export default function Memory(props:Props) {
  const {user,space}=props
  return <Browser key={JSON.stringify([user.workspace_id,user.sub,space.space,space.role])} {...props}/>
}

function Browser(props:Props) {
  const {space,user,request,t,denyGroup,links}=props
  const shared=space.kind==='shared'
  const path=root+'/'+encodeURIComponent(space.space)+'/entries'
  const location=useLocation()
  const navigate=useNavigate()
  const [input,setInput]=useState('')
  const [filter,setFilter]=useState({q:'',offset:0})
  const [facet,change]=useState(empty)
  const [expanded,expand]=useState(false)
  const [data,display]=useState<Results>()
  const [chosen,choose]=useState<Target>()
  const [failure,setFailure]=useState<{search:string; reason:'access'|'changed'|'network'}>()
  const error=failure?.search===location.search ? failure.reason : undefined
  const [editing,setEditing]=useState(false)
  const [creating,setCreating]=useState(false)
  const [publishing,setPublishing]=useState(false)
  const [notice,setNotice]=useState('')
  const heading=useRef<HTMLHeadingElement>(null)
  const trigger=useRef<{el:HTMLButtonElement;y:number}>(null)
  const field=useRef<HTMLInputElement>(null)
  const list=useRef<HTMLElement>(null)
  const pending=useRef<AbortController>(null)
  const selectedRow=useRef<Target>(undefined)
  const selection=useMemo(()=>{
    const hint=publicationHint(location.search)
    if (!hint) return chosen
    const row=selectedRow.current
    return row?.id===hint.id && row.revision===hint.revision ? row : hint
  },[location.key,location.search,chosen])
  const page=data?.page
  const alerts=useMemo(()=>findings(space.space,data?.evidence??[],!!filter.q),[space.space,data?.evidence,filter.q])
  const summary=data?.summary
  const detail=data?.detail && data.detail.id===selection?.id &&
    (!shared || data.detail.provenance?.revision===selection.revision) ? data.detail : undefined
  const options=data && facets(data,shared,t,facet,filter.q)
  const visible=options?.visible
  const hasFilter=!!(facet.tag || facet.date || facet.titles)

  function resetDetail() {
    pending.current?.abort()
    choose(undefined)
    setPublishing(false)
    setCreating(false)
    setEditing(false)
    setNotice('')
    display(old=>old && {...old,detail:undefined})
  }
  function clear() {
    resetDetail()
    if (location.search) navigate(location.pathname,{replace:true})
  }
  function fail(reason:unknown) {
    const code=status(reason)
    resetDetail()
    change(empty)
    trigger.current=null
    if (code===409 && selection) {
      display(old=>old && {page:{...old.page,items:old.page.items.filter(r=>r.id!==selection.id)}})
    } else display(undefined)
    if (code && [401,403,404,412].includes(code)) {
      setInput('')
      setFilter({q:'',offset:0})
      setFailure({search:location.search,reason:'access'})
    } else setFailure({search:location.search,reason:code===409?'changed':'network'})
  }
  function search(q:string,offset=0) {
    trigger.current=null
    clear()
    display(undefined)
    change(empty)
    expand(false)
    setInput(q)
    setFailure(undefined)
    setFilter({q:q.trim(),offset})
    if ((list.current?.getBoundingClientRect().top ?? 0)<0 || selection) field.current?.scrollIntoView({block:'center'})
  }
  function inspect(row:Entry,el:HTMLButtonElement) {
    const revision=shared?row.provenance!.revision:row.version
    trigger.current={el,y:window.scrollY}
    pending.current?.abort()
    setFailure(undefined)
    setNotice('')
    display(old=>old && {...old,detail:undefined})
    const target={id:row.id,revision,original:row}
    if (shared && uuid.test(row.id)) {
      selectedRow.current=target
      navigate({search:suffix(row.id,revision!)},{replace:!!location.search})
    } else choose(target)
  }

  // Hash edits can share a router key. Preserve failed targets in history,
  // but never carry a failed request or its error over to another target.
  useLayoutEffect(()=>{
    setFailure(old=>old?.search===location.search ? old : undefined)
    return ()=>pending.current?.abort()
  },[location.search])

  // Browser Back and the visible back button restore the same in-memory list.
  // Never put private IDs, search terms or scroll coordinates in the URL.
  useLayoutEffect(()=>{
    if (!selection || error) selectedRow.current=undefined
    if (selection && !error) {
      heading.current?.focus({preventScroll:true})
      if (matchMedia("(max-width:64rem)").matches) heading.current?.closest("section")?.scrollIntoView({block:"start"})
    } else if (trigger.current && page && !error) {
      trigger.current.el.focus({preventScroll:true})
      window.scrollTo(0,trigger.current.y)
      trigger.current=null
    }
  },[selection,error,!!page])

  useEffect(()=>{
    const shortcut=(event:KeyboardEvent)=>{
      if (document.querySelector('dialog[open]') || event.isComposing || event.ctrlKey || event.altKey || event.metaKey) return
      if (event.key==='Escape' && selection) clear()
      if (event.key==='/' && !(event.target as HTMLElement)?.closest('input,textarea,select,[contenteditable]') && !selection) {
        event.preventDefault()
        field.current?.focus()
      }
    }
    window.addEventListener('keydown',shortcut)
    return ()=>window.removeEventListener('keydown',shortcut)
  },[selection,location.search])

  useEffect(()=>{
    async function read(check=false) {
      pending.current?.abort()
      const active=pending.current=new AbortController()
      const signal=AbortSignal.any([active.signal,AbortSignal.timeout(10000)])
      async function allowed(confirmGroup=false) {
        const roster=await request<{items:PanelProps['space'][]}>(root,{signal})
        signal.throwIfAborted()
        const current=roster.items.find(s=>s.space===space.space)
        if (current) {
          if (current.role!==space.role || current.owner!==space.owner || current.kind!==space.kind ||
              !!current.graph!==!!space.graph || (space.personal_clients && !current.personal_clients)) {
            // The user may still be a reader. Rebuild the capability-bound shell.
            props.refresh()
            return false
          }
          if (!shared || !confirmGroup) return true
          try {
            await request(root+'/'+encodeURIComponent(space.space)+'/overview',{signal})
            signal.throwIfAborted()
            return true
          } catch (e) {
            if (signal.aborted || !(e instanceof ApiError) || e.status!==404) throw e
          }
        }
        fail({status:403})
        denyGroup?.(user,space.space)
        return false
      }
      try {
        if (check && (!await allowed(!!error) || error)) return
        const result=await readResults(props,filter,selection,signal)
        if (!signal.aborted) display(result)
      } catch (reason) {
        if (active.signal.aborted) return
        if (status(reason)===404) {
          display(old=>old && selection && {page:{...old.page,items:old.page.items.filter(r=>r.id!==selection.id)}})
          try {
            if (await allowed(true)) fail({status:409})
          } catch (e) { if (!active.signal.aborted) fail(e) }
        } else fail(reason)
      }
    }
    const recheck=()=>{ if (!document.hidden) void read(true) }
    if (!error) void read()
    const timer=window.setInterval(recheck,30000)
    window.addEventListener('focus',recheck)
    return ()=>{
      pending.current?.abort()
      window.clearInterval(timer)
      window.removeEventListener('focus',recheck)
    }
  },[request,filter,selection,error,space,user,denyGroup])

  const label=shared?t('已发布','Published'):space.note_access?t('个人空间','Personal space'):t('仅自己','Private')
  const placeholder=t('在当前空间搜索','Search this space')
  const retry=<button type="button" onClick={()=>search(filter.q)}><RefreshCw size={16}/>{t('重新查询','Search again')}</button>
  const agentSource=detail?.source?.startsWith('dm-product-') ? t('产品 Agent','Product Agent')
    : detail?.source?.startsWith('dm-development-') ? t('开发 Agent','Development Agent') : undefined
  const source=detail?.source==='coforge-dm' ? sourceLabel(detail,t) : agentSource || detail?.source || t('个人记忆','Private memory')
  const revision=detail?.provenance?.revision ?? detail?.version
  const date=detail && stamp(detail,summary)
  // Graph overview dates come from updated_at, not the declared effective time.
  const dateLabel=(entry:Entry)=>entry.change_kind?t('本版记录于','Recorded'):
    shared?t('当前版生效','Effective'):t('更新','Updated')
  const filters=options && <MemoryFilters options={options} summary={summary} shared={shared} t={t} q={filter.q}
    filter={facet} change={change} search={q=>search(q)}/>
  const controls=!error && !!page?.items.length && !!(filter.q || !shared || summary)
  return <section className={'mem-panel'+(selection && !error?' mem-open':'')}>
    <form className="mem-tools" role="search" onSubmit={event=>{event.preventDefault();search(input)}}>
      <label><Search size={19}/><input ref={field} type="search" value={input} maxLength={400} aria-label={placeholder}
        placeholder={placeholder} onChange={event=>setInput(event.target.value)}/>
        {!input && <kbd aria-hidden>/</kbd>}</label>
      <button className="mem-primary">{t('搜索','Search')}</button>
      {!error && page && !shared && space.owner && space.role==='write' &&
        <button type="button" aria-label={t('新建个人记忆','New private memory')} onClick={()=>setCreating(true)}>
          <Plus size={17}/><span>{t('新建个人记忆','New private memory')}</span></button>}
    </form>
    {creating && <CreateNote path={path} t={t} request={request} space={space} denied={fail}
      close={()=>setCreating(false)} saved={()=>search('')}/>}
    {error && <div className="mem-message" role="alert">
      <p>{error==='access'?t('空间不可用或访问权限已变化。','Space unavailable or access changed.')
        :error==='changed'?t('当前版本不可用，请重新查询。','This version is unavailable. Search again.')
        :t('加载失败，请稍后重试。','Unable to load. Please try again.')}</p>{retry}
    </div>}
    {(!error || !!page?.items.length) && <div className="mem-split">
      <section ref={list} className="mem-list" aria-label={t('记忆列表','Results')}>
        <div className="mem-meta" role="status">
          {shared?<Users size={16}/>:<LockKeyhole size={16}/>}{label}
          {page && !!page.items.length && !error && <span>{hasFilter
            ? t('本页','On page')+' '+visible?.length+' / '+page.items.length
            : (filter.offset+1)+'–'+(filter.offset+page.items.length)+(summary && !filter.q?' / '+summary.total:'')}</span>}
          {filter.q && !!page?.items.length && !error && <span>{shared
            ? t('全组搜索，含相关结果','Group search includes related results')
            : t('当前空间搜索，含相关结果','Space search includes related results')}</span>}
          {page?.mode && <span>{page.mode==='keyword'?t('关键词','Keyword')
            :page.mode==='deep6'?t('六路检索','Six-way search'):page.mode}
            {page.fallback && t(' · 已回退',' · Fallback')}</span>}
          {filter.q && <button onClick={()=>search('')}><X size={14}/>{filter.q}</button>}
          {shared && data?.limited && <span>{t('仅比对近期与本页短规则','Recent and on-page short rules only')}</span>}
          {controls && !selection && <button className="filter-toggle" aria-expanded={expanded} onClick={()=>expand(!expanded)}>
            <ListFilter size={16}/>{hasFilter?t('已筛选','Filtered'):t('筛选','Filter')}</button>}
        </div>
        {!page ? <p role="status">{t('正在加载…','Loading…')}</p>
         :!page.items.length ? <p role="status">{filter.q?t('未找到相关记忆','No matches')
           :shared?t('本组还没有已发布记忆','No publications yet'):t('还没有个人记忆','No private memories yet')}</p>
         :!visible?.length ? <p role="status">{t('本页没有符合筛选条件的记忆','No matches on this page')}</p>
         :<ul>{visible.map(row=>{
           const version=row.provenance?.revision ?? row.version
           const when=stamp(row,summary)
           return <li key={row.id}>
             <button aria-current={selection?.id===row.id} onClick={e=>inspect(row,e.currentTarget)}>
               <FileText size={18} aria-hidden/>
               <strong>{row.title}</strong>
               <span>{row.excerpt}</span>
               <small>{sourceLabel(row,t)}{version!=null && <b>v{version}</b>}
                 {when && <time dateTime={when}>{dateLabel(row)} · {day(when)}</time>}
                 {shared && <em>{warning(row,alerts.get(row.id),t)}</em>}
                 {shared && <code>{row.id.slice(0,8)}</code>}</small>
               <ChevronRight size={16} aria-hidden/>
             </button>
           </li>
         })}</ul>}
        {page && (filter.offset>0 || page.next_offset!=null) && <div className="mem-actions">
          <button disabled={!filter.offset} onClick={()=>search(filter.q,Math.max(0,filter.offset-limit))}>
            <ChevronLeft size={16}/>{t('上一页','Previous')}</button>
          <button disabled={page.next_offset==null} onClick={()=>search(filter.q,page.next_offset!)}>
            {t('下一页','Next')}<ChevronRight size={16}/></button>
        </div>}
      </section>
      {!selection && !!page?.items.length && !error && <div className={'facet-rail'+(expanded?' expanded':'')}>{filters}</div>}
      {selection && !error && <section className="mem-detail" aria-label={t('记忆详情','Details')}>
        <button className="mem-back" onClick={clear}><ArrowLeft size={16}/>{t('返回列表','Back to results')}</button>
        <h2 ref={heading} tabIndex={-1}>{detail?.title ?? t('正在核对版本…','Checking version…')}</h2>
        {detail && <>
          <div className="mem-meta"><b>{label}</b>{revision!=null && <span>v{revision}</span>}</div>
          {!shared && space.owner && detail.version!=null && detail.expired_document_reference===true &&
            <p className="doc-expired" role="status">
              {t('有资料引用已失效，请复核。','A document reference has expired. Please review it.')}
            </p>}
          <p className="mem-body">{detail.body ?? detail.excerpt}</p>
          {shared && detail.body==null && <div className="mem-warning">
            {t('以上为发布摘录，当前版本全文不可用。','Published excerpt only. Full text unavailable for this version.')}{retry}
          </div>}
          {shared && <PublicationReview key={JSON.stringify([detail.id,revision,detail.references,alerts.get(detail.id)?.map(a=>[a.peer.id,a.peer.provenance?.revision])])}
            row={detail} matches={alerts.get(detail.id)} entries={data?.evidence??[]} t={t}/>}
          <h3>{t('来源与版本','Source and version')}</h3>
          <dl>
            <dt>{t('范围','Scope')}</dt><dd>{space.name} · {shared?t('获授权的小组读者','Authorized readers'):label}</dd>
            <dt>{t('出处','Source')}</dt><dd>{shared?t('小组发布记录','Group publication'):source}</dd>
            {date && <><dt>{dateLabel(detail)}</dt><dd><time dateTime={date}>{localInstant(date,t)}</time></dd></>}
            {shared && <><dt>{t('空间 ID','Space ID')}</dt><dd>{detail.provenance?.space}</dd></>}
            <dt>{t('记录','Entry')}</dt><dd>{detail.id}</dd>
            {!shared && detail.origin && <><dt>{t('原文','Origin')}</dt><dd>{detail.origin} {detail.origin_message}</dd></>}
            {shared && <><dt>{t('追溯范围','Trace scope')}</dt><dd>{t('仅本组发布版。原消息需在来源频道重新核权。','Group publication only. Check access in the source channel for the original message.')}</dd></>}
          </dl>
          {shared && <div className="mem-links">
            {entities(detail.id,summary).map(key=><button key={key.id} onClick={()=>search(key.title)}>
              <Search size={14}/>{key.title}</button>)}
            {links.map(view=><Link key={view} relative="path" to={'../'+view+location.search}>
              {view==='graph'?t('在图谱中查看','View in graph'):view==='timeline'?t('在时间线中查看','View on timeline'):t('在资料库中查看','View in library')} ↗</Link>)}
          </div>}
          {!shared && space.owner && detail.version!=null && <ReferenceLink id={detail.id} version={detail.version} t={t}/>}
          {!shared && space.owner && space.personal_clients && (!detail.source || detail.source === 'coforge-dm' || agentSource) && detail.version != null && detail.body != null && <>
            <OwnerHistory key={detail.id} path={path+"/"+encodeURIComponent(detail.id)} head={detail.version} request={request} t={t}
              denied={fail} saved={()=>{search("")}}/>
            {space.note_access && detail.source!=="coforge-dm" && <NoteAccess key={detail.id+":"+detail.version} entry={detail.id}
              version={detail.version} agentNote={!!agentSource} request={request} space={space} t={t}/> }
            <button onClick={()=>setEditing(true)}>{t('更正个人记忆','Correct private memory')}</button>
            {editing && <CreateNote path={path+'/'+encodeURIComponent(detail.id)} space={space} request={request} t={t}
              previous={{title:detail.title,body:detail.body,version:detail.version}}
              denied={fail} close={()=>setEditing(false)} saved={()=>{search('')}}/>}
          </>}
          {!shared && space.owner && space.role === 'write' &&
            <button className="mem-primary" onClick={() => setPublishing(true)}><Send size={16} />{t('向小组发布结论', 'Publish a conclusion')}</button>}
          {notice && <p role="status">{notice}</p>}
          {publishing && <Publish path={root + '/' + encodeURIComponent(space.space) + '/publications/' + encodeURIComponent(detail.id)}
            request={request} t={t} denied={e=>{fail(e);props.refresh()}} close={message => { setPublishing(false); setNotice(message ?? '') }} />}
        </>}
      </section>}
    </div>}
  </section>
}
