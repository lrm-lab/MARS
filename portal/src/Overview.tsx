import {versionRecorded} from './localInstant'
import {useEffect, useRef, useState} from 'react'
import {ArrowLeft, ArrowUpRight, BookOpen, ChevronRight, CircleDot, GitFork, Link2, RefreshCw} from 'lucide-react'
import {ApiError, spacesPath, type PanelProps, type Translate} from './api'
import './overview.css'

type Row = {id:string; title:string; revision:number; effective_at?:string}
type Entity = {id:string; title:string}
type Edge = {a:string; b:string; relation:string; entry:string}
export type Summary = {space:string; total:number; items:Row[]; source:string; graph:'disabled'|'limited'|'ready'
  entities:Entity[]|null; edges:Edge[]|null}
type View = 'recent'|'all'|'entities'|'facts'|'mentions'|'source'
type Detail = {space:string; id:string; revision:number; body:string}
const dayKey = (date:Date) => [date.getFullYear(), String(date.getMonth()+1).padStart(2,'0'),
  String(date.getDate()).padStart(2,'0')].join('-')
const time = (iso:string) => new Date(iso).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'})
const pageSize = 8

export function validateSummary(s:Summary, space:string) {
  if (s.space!==space || s.source!=='mars-publication' || !Number.isSafeInteger(s.total) ||
      s.items.length!==Math.min(s.total,200) || !['disabled','limited','ready'].includes(s.graph)) throw Error()
  const ids = new Set(s.items.map(row=>row.id))
  if (ids.size!==s.items.length || s.items.some(row=>!Number.isSafeInteger(row.revision) || row.revision<1 ||
    !row.id || typeof row.title!=='string' || (s.graph==='disabled' && row.effective_at!==undefined))) throw Error()
  if (s.graph!=='ready') {
    if (s.entities!==null || s.edges!==null) throw Error()
    return
  }
  if (!s.entities || !s.edges || s.items.length!==s.total) throw Error()
  const entities = new Set(s.entities.map(item=>item.id))
  if (entities.size!==s.entities.length || s.edges.some(e=>!ids.has(e.entry) || !entities.has(e.a) ||
    (e.b===e.entry ? e.relation!=='mentions' : !entities.has(e.b)))) throw Error()
}

export default function Overview({user,space,request,t,denyGroup}:PanelProps & {denyGroup:(user:PanelProps['user'],id:string)=>void}) {
  const url=spacesPath+'/'+encodeURIComponent(space.space)
  const [tick,setTick]=useState(0)
  const [data,setData]=useState<Summary>()
  const [error,setError]=useState<number>()
  const mode=useRef<Summary['graph']>(undefined)
  const [selected,select]=useState<Row>()
  const [body,setBody]=useState<string>()
  const [view,setView]=useState<View>('recent')
  const [day,setDay]=useState('')
  const [entity,setEntity]=useState('')
  const [offset,setOffset]=useState(0)
  const listing=useRef<HTMLElement>(null)
  const focus=()=>requestAnimationFrame(()=>listing.current?.focus())
  function show(next:View, date='', id='') {
    setView(next); setDay(date); setEntity(id); setOffset(0); select(undefined); setBody(undefined); focus()
  }
  function reload() {
    mode.current=undefined
    setData(undefined); select(undefined); setBody(undefined); setError(undefined)
    setView('recent'); setDay(''); setEntity(''); setOffset(0); setTick(n=>n+1)
  }
  useEffect(()=>{
    let pending:AbortController|undefined
    async function refresh() {
      pending?.abort()
      pending=new AbortController()
      const previous=pending.signal
      const signal=AbortSignal.any([previous,AbortSignal.timeout(8000)])
      try {
        const summary=await request<Summary>(url+'/overview',{signal})
        if (signal.aborted) return
        validateSummary(summary,space.space)
        // Old selections, entity labels and dates cannot survive a capability change.
        if (mode.current && mode.current!==summary.graph) throw new ApiError(409)
        mode.current=summary.graph
        let content:string|undefined
        if (selected) {
          const i=summary.items.findIndex(row=>row.id===selected.id && row.revision===selected.revision)
          if (i<0) throw new ApiError(409)
          // A missing publication need not mean the group was revoked. Check
          // the overview once, under the same timeout, before dropping the group.
          const detail=async <T,>(path:string)=>{
            try {return await request<T>(path,{signal})}
            catch (e) {
              if (signal.aborted || !(e instanceof ApiError) || e.status!==404) throw e
              setData(undefined); setBody(undefined)
              validateSummary(await request<Summary>(url+'/overview',{signal}),space.space)
              throw new ApiError(409)
            }
          }
          if (summary.graph==='disabled') {
            // The normal published list grants an excerpt only. Never use
            // the group's unversioned entry route as a fallback.
            type Hit={id:string;space:string;excerpt:string;provenance:{entry:string;space:string;revision:number}}
            const result=await detail<{items:Hit[]}>(url+'/entries?published=1&limit=1&offset='+i)
            const hit=result.items[0]
            if (hit?.id!==selected.id || hit.space!==summary.space || hit.provenance?.space!==summary.space ||
                hit.provenance.entry!==hit.id || hit.provenance.revision!==selected.revision) throw new ApiError(409)
            content=hit.excerpt
          } else {
            const hit=await detail<Detail>(url+'/graph/'+encodeURIComponent(selected.id)+'?revision='+selected.revision)
            if (hit.id!==selected.id || hit.space!==summary.space || hit.revision!==selected.revision) throw new ApiError(409)
            content=hit.body
          }
          if (typeof content!=='string') throw Error()
        }
        if (!signal.aborted) {setData(summary); setBody(content); setError(undefined)}
      } catch (e) {
        if (!previous.aborted) {
          setData(undefined); setBody(undefined); select(undefined); setDay(''); setEntity('')
          if (e instanceof ApiError && e.status===404) denyGroup(user,space.space)
          setError(e instanceof ApiError ? e.status : 0)
        }
      }
    }
    if (error!==undefined) return
    function offline() {
      pending?.abort(); setData(undefined); select(undefined); setBody(undefined); setError(0)
    }
    window.addEventListener('offline',offline)
    refresh()
    const timer=setInterval(refresh,30000)
    window.addEventListener('focus',refresh)
    return ()=>{pending?.abort(); clearInterval(timer); window.removeEventListener('focus',refresh); window.removeEventListener('offline',offline)}
  },[tick,url,space.space,request,selected,error,denyGroup,user])
  if (error!==undefined) return <section role="alert">
    <p>{error===404 ? t('小组不可用或已无权访问。','This group is unavailable or access was removed.')
      : error===409 ? t('发布版或权限已变化，请刷新核对。','Publication or access changed. Refresh to check.')
      : t('总览加载失败，请重试。','Overview could not load. Try again.')}</p>
    <button onClick={reload}><RefreshCw size={16}/>{t('重试','Retry')}</button></section>
  if (!data) return <p role="status">{t('正在核对当前发布版…','Checking current publications…')}</p>

  const {items,edges,entities,total,graph}=data
  const names=new Map(entities?.map(e=>[e.id,e.title]))
  const records=new Map(items.map(r=>[r.id,r]))
  const facts=edges?.filter(e=>e.b!==e.entry)
  const mentions=edges?.filter(e=>e.b===e.entry)
  const labels={recent:t('近期发布记录','Recent publications'),all:t('已发布记忆','Publications'),
    entities:t('实体','Entities'),facts:t('实体间关系','Fact relations'),mentions:t('引用连线','Mentions'),
    source:t('小组发布','Group publications')}
  const cards=[
    ['all',total,BookOpen],['entities',entities?.length,CircleDot],
    ['facts',facts?.length,GitFork],['mentions',mentions?.length,Link2]
  ] as const
  const period=day==='7' || day==='30'
  const range=period ? localDays(Number(day)) : [day]
  const rows=items.filter(r=>!day || (r.effective_at && range.includes(dayKey(new Date(r.effective_at)))))
  const lines=view==='facts' ? facts : view==='mentions' ? mentions :
    entity ? mentions?.filter(e=>e.a===entity) : undefined
  const list=view==='entities' && !entity ? entities : undefined
  const count=(list ?? lines ?? rows).length
  const start=offset>=count ? 0 : offset
  const more=items.length<total
  const dated=items.every(r=>r.effective_at && Number.isFinite(Date.parse(r.effective_at)))
  const heading=period ? t('近 '+day+' 天','Last '+day+' days') : day || names.get(entity) || labels[view]
  function publication(r:Row, context?:string) {
    return <button className="ov-row" key={r.id} onClick={()=>{setBody(undefined); select(r); focus()}}>
      <span>{context && <small>{context}</small>}<strong>{r.title}</strong>
        <small>{r.id.slice(0,8)} · v{r.revision}{r.effective_at && Number.isFinite(Date.parse(r.effective_at)) && ' · '+versionRecorded(t)+' · '+time(r.effective_at)}</small></span>
      <ChevronRight size={17}/></button>
  }
  return <section className="ov">
    <div className="ov-top"><span>{t('本组当前可见 · 每条发布只计一次','Visible to this group · Each publication counted once')}</span>
      <button onClick={reload}><RefreshCw size={15}/>{t('刷新','Refresh')}</button></div>
    <div className="ov-metrics">{cards.map(([key,value,Icon])=>
      <button key={key} disabled={value==null} aria-pressed={view===key && !day} onClick={()=>show(key)}>
        <span><Icon size={17}/>{labels[key]}</span><strong>{value??'—'}</strong>
        {value!=null && <ArrowUpRight size={16}/>}</button>)}</div>
    {graph==='ready' ? <p className="ov-note">{t('共 ','Total ')}{total+names.size}{t(' 个节点，',' nodes · ')}
      {edges!.length}{t(' 条连线。引用连接实体与发布记录，同一事实有多条出处时分别计数。',' links. Mentions connect entities to records. Each source counts separately.')}</p>
      : <p className="ov-note">{graph==='disabled' ? t('本组未启用图谱，无法查看本版记录时间、实体及关系。','Graph disabled for this group. Version timestamps, entities and links are unavailable.')
        : t('超出图谱汇总上限，未显示全组实体和连线数。','Graph limit reached. Group entity and link counts unavailable.')}</p>}
    {total===0 ? <p className="ov-box">{t('本组还没有可见的已发布记忆。','No visible publications in this group yet.')}</p> : <>
      <div className="ov-grid">
        {graph!=='disabled' && !more && dated && <Distribution items={items} t={t} day={day} pick={d=>show('all',d)}/>}
        <section className="ov-box ov-source"><h2>{t('来源分布','By source')}</h2>
          <button onClick={()=>show('source')}><span>{labels.source}</span><b>{total} · 100%</b><ChevronRight size={16}/></button>
          <p>{t('可追溯到本组发布版。未提供原始连接器、作者或频道。','Only group publications are verified. Original connectors, authors and channels are unavailable.')}</p>
        </section>
      </div>
      {!dated && graph!=='disabled' && <p className="ov-note">{t('本版记录时间不完整，暂不展示日期分布。','Version timestamps incomplete. Distribution unavailable.')}</p>}
      {more && <p className="ov-note">{t('总数覆盖全组。此处仅列前 200 条，不展示不完整的日期分布。更多记录请到「记忆」查询。','Total covers the group. Only 200 records listed. Date distribution omitted. Search Memory for more.')}</p>}
      <section className="ov-box ov-list" ref={listing} tabIndex={-1} aria-label={t('核对记录','Inspect records')}>
        {selected ? <article>
          <button onClick={()=>{select(undefined);setBody(undefined);focus()}}><ArrowLeft size={16}/>{t('返回列表','Back to list')}</button>
          <h2>{selected.title}</h2>
          <p>{labels.source} · v{selected.revision} · {selected.id}</p>
          <p>{t('小组','Group')} · {space.name} · {space.space}</p>
          {selected.effective_at && Number.isFinite(Date.parse(selected.effective_at)) && <p>{versionRecorded(t)} · {time(selected.effective_at)}</p>}
          {graph==='disabled' && <p>{t('仅显示发布摘要','Publication excerpt only')}</p>}
          <div className="ov-body">{body??t('正在核对出处…','Checking source…')}</div>
        </article> : <>
          <div className="ov-top"><h2>{heading}</h2>
            {view!=='recent' && <button onClick={()=>show('recent')}>{labels.recent}</button>}</div>
          {!count && <p>{t('没有符合条件的记录。','No matching records.')}</p>}
          {list ? list.slice(start,start+pageSize).map(e=><button key={e.id} className="ov-row" onClick={()=>show('entities','',e.id)}>
            <span>{e.title}</span><small>{mentions?.filter(m=>m.a===e.id).length} {t('条出处','sources')}</small><ChevronRight size={17}/></button>)
            : lines ? lines.slice(start,start+pageSize).map(e=>
              <div key={JSON.stringify([e.a,e.b,e.relation,e.entry])}>{publication(records.get(e.entry)!,
                e.b===e.entry ? names.get(e.a) : [names.get(e.a),e.relation,names.get(e.b)].join(' → '))}</div>)
            : rows.slice(start,start+pageSize).map(r=>publication(r))}
          {count>pageSize && <div className="ov-top">
            <button disabled={!start} onClick={()=>{setOffset(start-pageSize);focus()}}>{t('上一页','Previous')}</button>
            <span>{start+1}–{Math.min(start+pageSize,count)} / {count}</span>
            <button disabled={start+pageSize>=count} onClick={()=>{setOffset(start+pageSize);focus()}}>{t('下一页','Next')}</button></div>}
        </>}
      </section>
    </>}
  </section>
}

function localDays(days:number) {
  const now=new Date()
  return Array.from({length:days},(_,i)=>dayKey(new Date(now.getFullYear(),now.getMonth(),now.getDate()+1-days+i)))
}

function Distribution({items,t,day,pick}:{items:Row[]; t:Translate; day:string; pick:(d:string)=>void}) {
  const [days,range]=useState(7)
  const end=useRef<HTMLDivElement>(null)
  useEffect(()=>{if(end.current) end.current.scrollLeft=end.current.scrollWidth},[days])
  const dates=localDays(days)
  const buckets=items.map(r=>r.effective_at && dayKey(new Date(r.effective_at)))
  const heights=dates.map(d=>buckets.filter(b=>b===d).length)
  const max=Math.max(1,...heights)
  return <section className="ov-box ov-chart">
    <div className="ov-top"><h2>{t('本版记录时间分布','Current versions by date recorded')}</h2>
      <div>{[7,30].map(n=><button key={n} aria-pressed={days===n} onClick={()=>{range(n); if(day) pick(String(n))}}>{n}{t(' 天','d')}</button>)}</div></div>
    <div className="ov-bars" ref={end}>{dates.map((d,i)=>
      <button key={d} aria-label={d+' · '+heights[i]} aria-pressed={day===d} onClick={()=>pick(d)}>
        <b>{heights[i]}</b><i style={{height:Math.max(2,78*heights[i]/max)}}/><span>{Number(d.slice(5,7))}/{Number(d.slice(8))}</span>
      </button>)}</div>
    <button className="ov-period" onClick={()=>pick(String(days))}>
      {t('近 '+days+' 天','Last '+days+' days')} · {heights.reduce((a,b)=>a+b,0)}<ChevronRight size={14}/>
    </button>
    <p>{Intl.DateTimeFormat().resolvedOptions().timeZone} · {t('含今天。更正后按新版本日期计，撤回移除。此图不统计历史操作。','Includes today. Edits move records and withdrawals remove them. Historical activity is excluded.')}</p>
  </section>
}
