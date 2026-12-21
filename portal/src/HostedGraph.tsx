import {versionRecorded} from './localInstant'
import {useEffect, useLayoutEffect, useMemo, useRef, useState} from 'react'
import {Link, useLocation, useNavigate} from 'react-router'
import {ArrowLeft, ArrowUpRight, ChevronRight, Search, SlidersHorizontal} from 'lucide-react'
import {ApiError, spacesPath, type PanelProps, type User} from './api'
import * as Memory from './Memory'
import NetworkCanvas from './NetworkCanvas'
import {OutsideLimit, loadNetwork, target, type Filter, type Network, type Picked, type Source} from './hostedNetwork'
import './graph.css'
import './hosted-network.css'

export const supportsEntry=true
const zone=Intl.DateTimeFormat().resolvedOptions().timeZone
const localTime=(value:string)=>new Date(value).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'})
type Props=PanelProps & {denyGroup?:(user:User,id:string)=>void}

// Errors close the detail, not the membership check. Never retry a failed
// item just because the tab regained focus or a timer fired.
function GroupWatch({space,user,request,denyGroup}:Props) {
  const navigate=useNavigate()
  useEffect(()=>{
    let pending:AbortController|undefined
    async function check() {
      pending?.abort()
      const active=pending=new AbortController()
      const signal=AbortSignal.any([active.signal,AbortSignal.timeout(5000)])
      try {
        await request(spacesPath+'/'+encodeURIComponent(space.space)+'/overview',{signal})
      } catch (e) {
        if (signal.aborted || !(e instanceof ApiError) || e.status!==404) return
        if (denyGroup) return denyGroup(user,space.space)
        // Older shells do not pass denyGroup here. Leave the stale picker
        // without opening another space or replaying the failed link.
        navigate('/invalid',{replace:true})
      }
    }
    check()
    const timer=window.setInterval(check,30000)
    window.addEventListener('focus',check)
    window.addEventListener('online',check)
    return ()=>{
      pending?.abort();window.clearInterval(timer)
      window.removeEventListener('focus',check);window.removeEventListener('online',check)
    }
  },[navigate,denyGroup,request,space.space,user])
  return null
}

export default function HostedGraph(props:Props) {
  const {space,t}=props
  if (space.kind!=='shared'||space.graph!==true)
    return <>{space.kind==='shared' && <GroupWatch {...props}/>}
      <p role="alert">{t('本空间未启用小组图谱。','Group graph unavailable.')} <Link to="../memory" relative="path">{t('记忆','Memory')}</Link></p></>
  return <Explorer {...props}/>
}

function Explorer(props:Props) {
  const {space,request,t}=props
  const location=useLocation(), navigate=useNavigate()
  const memoryLinks=Reflect.get(Memory,'supportsEntry')===true
  const [text,setText]=useState('')
  // Save only date controls in history. Search and entity labels stay in this component.
  const [filter,setFilter]=useState<Filter>(()=>{
    const saved=location.state?.graph
    return {q:'',axis:saved?.axis==='event'?'event':'recorded',
      day:/^\d{4}-\d\d-\d\d$/.test(saved?.day)?saved.day:''}
  })
  const [entity,choose]=useState('')
  // Manual hash edits can share the same history key. Scope both the
  // failure and the verified source body to this particular navigation.
  const [graph,show]=useState<Network & {location:typeof location}>()
  const [failedAt,fail]=useState<{location:typeof location;partial:boolean}>()
  const error=failedAt?.location===location
  const [progress,count]=useState(0)
  const panel=useRef<HTMLElement>(null), map=useRef<HTMLDivElement>(null)
  const restore=useRef<{top:number;scroll:number}|undefined>(undefined)
  const focus=useRef(false)
  const pick=useMemo<Picked|undefined>(()=>{
    try {return target(location.search) || (entity ? {id:entity}:undefined)}
    catch {return {id:''}}
  },[location.search,entity])
  const selected=pick?.id
  const node=selected && graph?.lookup.get(selected)
  const current=selected && graph?.sources.get(selected)
  const detail=current && graph?.location===location && current.revision===pick?.revision && graph?.detail?.id===current.id
  const ready=node && (node.collection==='entity' || detail)
  function route(source?:Source) {
    const search=source?'?entry='+source.id+'&revision='+source.revision:''
    if (search!==location.search)
      navigate({pathname:location.pathname,search},{replace:true,state:{graph:{axis:filter.axis,day:filter.day}}})
  }
  function search(next:Filter) {
    show(undefined); count(0); choose(''); fail(undefined); setFilter(next); route()
    restore.current=undefined
    focus.current=false
  }
  function inspect(id:string) {
    const source=graph?.sources.get(id)
    if (source && entity && !current) restore.current={top:window.scrollY,scroll:panel.current?.scrollTop??0}
    if (!source) {choose(id);restore.current=undefined}
    // A repeated activation keeps the selection but still brings it into view.
    if (id===selected) {
      panel.current?.focus({preventScroll:true})
      panel.current?.scrollIntoView({block:'nearest'})
      return
    }
    focus.current=true
    route(source)
  }
  function back() {
    if (!current || !entity) {
      choose(''); restore.current=undefined
      map.current?.focus({preventScroll:true})
      map.current?.scrollIntoView({block:'nearest'})
    }
    focus.current=!!(current && entity)
    route()
  }
  useLayoutEffect(()=>{
    if (!focus.current || !ready || !panel.current) return
    focus.current=false
    const el=panel.current
    el.focus({preventScroll:true})
    if (!current && restore.current) {
      el.scrollTop=restore.current.scroll
      window.scrollTo(0,restore.current.top)
      restore.current=undefined
    } else {
      el.scrollTop=0
      if (el.getBoundingClientRect().top<0 || el.getBoundingClientRect().top>window.innerHeight*.5)
        el.scrollIntoView({block:'start'})
    }
  },[ready,selected,current])

  useEffect(()=>{
    if (error) return
    let pending:AbortController|undefined
    function clear(e:unknown) {
      pending?.abort()
      show(undefined); setText(''); choose(''); count(0)
      fail({location,partial:e instanceof OutsideLimit})
    }
    async function refresh() {
      pending?.abort()
      const active=pending=new AbortController()
      const signal=AbortSignal.any([active.signal,AbortSignal.timeout(18000)])
      try {
        if (pick && !pick.id) throw Error()
        const data=await loadNetwork(request,space.space,filter,pick,signal,n=>{
          if (!signal.aborted) count(n)
        })
        if (!signal.aborted) {show({...data,location});count(0)}
      } catch (e) {
        if (active.signal.aborted) return
        clear(e)
      }
    }
    refresh()
    const timer=window.setInterval(refresh,30000)
    window.addEventListener('focus',refresh)
    window.addEventListener('offline',clear)
    return ()=>{
      pending?.abort();window.clearInterval(timer)
      window.removeEventListener('focus',refresh);window.removeEventListener('offline',clear)
    }
  },[filter,pick,request,space.space,error,location])

  function times(s:Source) {
    const event=t('发生','Event')+' · '+(s.event_time?localTime(s.event_time):t('未确认','Unconfirmed'))
    const recorded=t('首次录入','First recorded')+' · '+localTime(s.recorded_at)
    return <div className="group-clocks" title={zone}>
      <span>{filter.axis==='event'?event:recorded}</span>
      <span>{filter.axis==='event'?recorded:event}</span>
      <span>{versionRecorded(t)} · {localTime(s.effective_at)}</span>
    </div>
  }
  const hint=t('查询实体、关系或发布内容','Find entities, relations or publications')
  const facts=graph?.edges.filter(e=>e.b!==e.entry)??[]
  const links=graph?.edges.filter(e=>e.b===e.entry)??[]
  const title=(id:string)=>graph!.lookup.get(id)!.title
  function sourceTitle(id:string) {
    const label=title(id)
    const same=graph!.nodes.filter(n=>n.collection==='publication' && n.title===label)
    if (same.length<2) return label
    const relation=facts.find(e=>e.entry===id && (e.a===selected || e.b===selected))
    const other=relation && title(relation.a===selected?relation.b:relation.a)
    const short=id.slice(0,8)
    const code=same.some(n=>n.id!==id && n.id.startsWith(short))?id:short
    return [label,relation?.relation,other,code].filter(Boolean).join(' · ')
  }
  const group=graph?.nodes.filter(n=>n.collection==='entity')??[]
  const degree=new Map<string,number>()
  for (const e of links) degree.set(e.a,(degree.get(e.a)??0)+1)
  const ranked=group.sort((a,b)=>degree.get(b.id)!-degree.get(a.id)! || a.title.localeCompare(b.title))
  const related=facts.filter(e=>e.a===selected||e.b===selected||e.entry===selected)
  const sourceIDs=links.filter(e=>e.a===selected).map(e=>e.entry)
  const label=(id:string)=>sourceTitle(id)+' · v'+graph!.sources.get(id)!.revision
  return <section className="kg hg">
    <div className="hg-filters">
      <form className="kg-tools" role="search" onSubmit={e=>{e.preventDefault();search({...filter,q:text.trim()})}}>
        <input type="search" aria-label={hint} placeholder={hint} value={text} maxLength={160} onChange={e=>setText(e.target.value)}/>
        <button><Search size={16}/>{t('查询','Search')}</button>
      </form>
      <div className="kg-tools group-filter">
        <select aria-label={t('回看视角','Time axis')} value={filter.axis}
          onChange={e=>search({...filter,axis:e.target.value as Filter['axis']})}>
          <option value="recorded">{t('按录入时间','Recorded time')}</option>
          <option value="event">{t('按发生时间','Event time')}</option>
        </select>
        <label>{t('截至','Through')} <input aria-label={t('截至日期','Through date')} type="date" value={filter.day}
          onChange={e=>search({...filter,day:e.target.value})}/></label>
        {filter.day && <button onClick={()=>search({...filter,day:''})}>{t('清除日期','Clear date')}</button>}
      </div>
    </div>
    <small className="hg-note">{zone} · {t('截至当地当日结束，仅看当前发布版。','Through local end of day. Current publications only.')}{' '}
      {filter.axis==='event'?t('按发生时间可见补录，选日期后排除未确认时间。','Includes late entries. A date excludes unconfirmed events.')
        :t('本版记录时间晚于截止日的内容不显示，不回放旧版。','Versions recorded after the cutoff are excluded. Earlier versions are not replayed.')}</small>
    {error && <GroupWatch {...props}/>}
    {error?<p role="alert">{failedAt.partial
      ? t('仅加载前 16 页，未能定位该版本。请缩小查询范围。','Only the first 16 pages loaded. Version not located. Narrow the search.')
      :t('图谱或出处已变化、定位超出范围或无权访问。请重新查询。','Graph, source or access changed, or selection out of range. Search again.')}</p>
      :!graph?<p role="status">{progress?t('仅获取部分数据，正在复核 · 已读页数 ','Partial results, verifying pages · ')+progress:t('正在加载…','Loading…')}</p>
      :<>
        {graph.partial && <p role="status" className="hg-partial">{t('部分结果 · 达到 16 页上限，计数仅含已加载内容。请缩小查询范围。','Partial results · 16-page limit. Counts cover loaded data only. Narrow the search.')}</p>}
        {filter.q && <p className="hg-note"><SlidersHorizontal size={14}/> {t('当前筛选','Filtered by')} · {filter.q}</p>}
        {!graph.nodes.length?<p>{t('没有符合条件的记忆。','No memories in this range.')}</p>:
        <div className="hg-grid">
          <div className="kg-map" ref={map} tabIndex={-1}>
            <div className="hg-head">
              <h2>{graph.partial?t('部分网络','Partial network'):filter.q||filter.day?t('筛选结果','Filtered network'):t('全局网络','Full network')}</h2>
              <span className="hg-total">{graph.nodes.length} {t('节点','nodes')} · {graph.edges.length} {t('连线','links')}</span>
            </div>
            <NetworkCanvas graph={graph} selection={selected} inspect={inspect} t={t}/>
            <div className="hg-key">
              <span><i/>{t('实体','Entities')} {group.length}</span>
              <span><i/>{t('发布','Publications')} {graph.sources.size}</span>
              <span><i/>{t('关系','Relations')} {facts.length}</span>
              <span><i/>{t('引用','Citations')} {links.length}</span>
            </div>
          </div>
          <section className={node?'kg-focus':'hg-index'} ref={panel} tabIndex={-1} aria-live="polite">
            {node?<><button className="hg-back" onClick={back}><ArrowLeft size={16}/>{current && entity?t('返回实体','Back to entity'):t('返回图谱','Back to graph')}</button>
              <h2>{node.title}</h2>
              {current? detail?<>
                <small>{t('发布记录','Publication')} · {current.id} · v{current.revision}</small>
                {times(current)}
                <p className="kg-body">{graph.detail?.body}</p>
                {memoryLinks && <Link className="hg-memory" to={'../memory?entry='+current.id+'&revision='+current.revision} relative="path">
                  {t('在记忆中打开','Open in memory')} <ArrowUpRight size={16}/></Link>}
              </>:<p role="status">{t('正在核对出处…','Checking source…')}</p>
              :<p className="meta">{sourceIDs.length} {t('条关联发布','linked publications')}</p>}
              {related.length>0 && <><h3>{t('实体关系','Relationships')}</h3>
                {related.map((e,i)=><div key={i} className="hg-triple">
                  {[e.a,e.b].map((id,k)=><span key={k}>
                    {!!k && <em> → {e.relation} → </em>}
                    {id===selected?<strong>{title(id)}</strong>:<button onClick={()=>inspect(id)}>{title(id)}</button>}
                  </span>)}
                  {!current && <button className="hg-cite" onClick={()=>inspect(e.entry)}>{t('出处','Source')} {sourceIDs.indexOf(e.entry)+1}</button>}
                </div>)}</>}
              {!current && <><h3>{t('关联发布','Sources')}</h3>
                {sourceIDs.map((id,i)=><button className="kg-link" key={id} onClick={()=>inspect(id)}>{i+1}. {label(id)}</button>)}</>}
            </>:<>
              <h2>{t('探索实体','Explore entities')}</h2>
              <p className="meta">{t('按关联发布数排列','Ranked by linked publications')}</p>
              {ranked.map(n=><button key={n.id} onClick={()=>inspect(n.id)}>
                <span>{n.title}</span><b>{degree.get(n.id)}</b><ChevronRight size={15}/></button>)}
              {!ranked.length && <p>{t('没有可提取的实体，请查看下方发布列表。','No entities. See publications below.')}</p>}
            </>}
          </section>
        </div>}
        {!!graph.sources.size && <section className="group-timeline">
          <h2>{t('发布与出处','Published sources')} · {graph.sources.size}</h2>
          <ol>{Array.from(graph.sources.values(),s=><li key={s.id}>
            <button className="kg-link" onClick={()=>inspect(s.id)}>{label(s.id)}</button>
            {times(s)}
          </li>)}</ol>
        </section>}
      </>}
  </section>
}
