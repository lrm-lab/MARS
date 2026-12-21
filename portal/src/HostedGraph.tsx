import { useEffect, useState } from 'react'
import { ArrowLeft, ChevronLeft, ChevronRight, Search } from 'lucide-react'
import { spacesPath, type PanelProps } from './api'
import { MapView } from './MapView'
import type { Graph } from './Timeline'

type Source = { id:string; revision:number; space:string }
type TimedSource = Source & { event_time:string|null; recorded_at:string; effective_at:string }
type Axis = 'recorded'|'event'
const zone = Intl.DateTimeFormat().resolvedOptions().timeZone
function localTime(value:string) {
  return new Date(value).toLocaleString(undefined,{timeZoneName:'shortOffset'})
}
type Page = Omit<Graph,'edges'> & { edges:(Graph['edges'][number] & {entry:string})[]; space:string; sources:TimedSource[]; next_offset:number|null }
type Detail = Source & { title:string; body:string }

export default function HostedGraph({space,request,t}:PanelProps) {
  const [text,setText] = useState('')
  const [filter,setFilter] = useState({q:'',offset:0,axis:'recorded' as Axis,day:''})
  const [page,setPage] = useState<Page>()
  const [selection,select] = useState<{id:string;revision?:number}>()
  const selected = selection?.id
  const [detail,setDetail] = useState<Detail>()
  const [error,setError] = useState(false)
  const url = spacesPath+'/'+encodeURIComponent(space.space)+'/graph'

  function search(q:string,offset=0,axis=filter.axis,day=filter.day) {
    setPage(undefined)
    setDetail(undefined)
    select(undefined)
    setError(false)
    setFilter({q,offset,axis,day})
  }
  function inspect(id:string) {
    setDetail(undefined)
    select(id ? {id,revision:page?.sources.find(s=>s.id===id)?.revision} : undefined)
    setPage(undefined)
  }

  useEffect(()=>{
    const controller = new AbortController()
    const signal = controller.signal
    let busy = false
    async function refresh() {
      if (busy || signal.aborted) return
      busy = true
      try {
        const params = new URLSearchParams({q:filter.q, offset:String(filter.offset),axis:filter.axis})
        if (filter.day) {
          const end = new Date(filter.day+'T23:59:59.999')
          params.set('until',end.toISOString().replace('.999Z','.999999Z'))
        }
        const data = await request<Page>(url+'?'+params,{signal})
        if (signal.aborted) return
        if (data.space!==space.space || data.sources.some(s=>s.space!==space.space || !Number.isSafeInteger(s.revision) || s.revision<1))
          throw Error()
        let record:Detail|undefined
        if (selected) {
          if (!data.nodes.some(n=>n.id===selected)) throw Error()
          const source = data.sources.find(s=>s.id===selected)
          if (source) {
            if (selection?.revision!==source.revision) throw Error()
            record = await request<Detail>(url+'/'+encodeURIComponent(source.id)+'?revision='+source.revision,{signal})
            if (record.id!==source.id || record.space!==space.space || record.revision!==source.revision) throw Error()
          }
        }
        if (!signal.aborted) {setPage(data); setDetail(record)}
      } catch {
        if (!signal.aborted) {
          controller.abort()
          setPage(undefined)
          setDetail(undefined)
          setText('')
          select(undefined)
          setError(true)
        }
      } finally {busy=false}
    }
    if (error) return
    refresh()
    const timer = window.setInterval(refresh,30000)
    window.addEventListener('focus',refresh)
    return ()=>{controller.abort();window.clearInterval(timer);window.removeEventListener('focus',refresh)}
  },[filter,selection,request,url,space.space,error])

  const node = page?.nodes.find(n=>n.id===selected)
  const linked = page?.edges.filter(e=>e.a===selected && page.sources.some(s=>s.id===e.b))
  function sourceTitle(id:string) {
    const nodes = page?.nodes ?? []
    const title = nodes.find(n=>n.id===id)?.title
    const same = nodes.filter(n=>n.collection==='publication' && n.title===title)
    if (same.length<2) return title
    const relation = page?.edges.find(e=>e.entry===id && e.b!==id && (e.a===selected || e.b===selected))
    const other = relation && nodes.find(n=>n.id===(relation.a===selected ? relation.b : relation.a))
    const short = id.slice(0,8)
    const code = same.some(n=>n.id!==id && n.id.startsWith(short)) ? id : short
    return [title,relation?.relation,other?.title,code].filter(Boolean).join(' · ')
  }
  function times(s:TimedSource) {
    const event = t('发生','Event')+' · '+(s.event_time ? localTime(s.event_time) : t('未确认','Unconfirmed'))
    const recorded = t('首次录入','First recorded')+' · '+localTime(s.recorded_at)
    return <div className="group-clocks">
      <span>{filter.axis==='event'?event:recorded}</span>
      <span>{filter.axis==='event'?recorded:event}</span>
      <span>{t('当前版生效','Current version effective')} · {localTime(s.effective_at)}</span>
    </div>
  }
  const current = page?.sources.find(s=>s.id===selected)
  const hint = t('查询实体、关系或发布内容','Find entities, relations or publications')
  return <section className="kg">
    <form className="kg-tools" role="search" onSubmit={e=>{e.preventDefault();search(text.trim())}}>
      <input type="search" aria-label={hint} placeholder={hint} value={text} maxLength={160} onChange={e=>setText(e.target.value)}/>
      <button><Search size={16}/>{t('查询','Search')}</button>
    </form>
    <div className="kg-tools group-filter">
      <select aria-label={t('回看视角','Time axis')} value={filter.axis}
        onChange={e=>search(text.trim(),0,e.target.value as Axis)}>
        <option value="recorded">{t('按录入时间','Recorded time')}</option>
        <option value="event">{t('按发生时间','Event time')}</option>
      </select>
      <label>{t('截至','Through')} <input aria-label={t('截至日期','Through date')} type="date" value={filter.day}
        onChange={e=>search(text.trim(),0,filter.axis,e.target.value)}/></label>
      {filter.day && <button onClick={()=>search(text.trim(),0,filter.axis,'')}>{t('清除日期','Clear date')}</button>}
    </div>
    <small>{zone} · {t('截至当地当日结束，仅看当前发布版。','Through local end of day. Current publications only.')}{' '}
      {filter.axis==='event' ? t('按发生时间可见补录，选日期后排除未确认时间。','Includes late entries. A date excludes unconfirmed events.')
        : t('当前版在截止日后才生效的记录不显示，不回放旧版。','Versions effective after the cutoff are excluded. Earlier versions are not replayed.')}</small>
    {error ? <p role="alert">{t('图谱或出处已变化，或访问权限已失效。请重新查询。','Graph, source or access changed. Search again.')}</p>
      : !page ? <p role="status">{t('正在加载…','Loading…')}</p>
      : node ? <article className="kg-focus" aria-live="polite">
        <button onClick={()=>inspect('')}><ArrowLeft size={16}/>{t('返回图谱','Back to graph')}</button>
        <h2>{node.title}</h2>
        {node.collection==='entity' ? <>
          <h3>{t('关联发布','Sources')}</h3>
          {linked?.map(e=><button className="kg-link" key={e.b} onClick={()=>inspect(e.b)}>
            {sourceTitle(e.b)} · v{page.sources.find(s=>s.id===e.b)?.revision}
          </button>)}
        </> : detail ? <>
          <small>{t('发布记录','Publication')} · {detail.id} · v{detail.revision}</small>
          {current && times(current)}
          <p className="kg-body">{detail.body}</p>
        </> : <p>{t('正在核对出处…','Checking source…')}</p>}
      </article> : <>
        <p className="meta">{t('本页计数','Page counts')} · {filter.q ? t('筛选','Filter')+' “'+filter.q+'”' : t('全部关键词','All keywords')}
          {' · '}{filter.day ? t('截至 ','Through ')+filter.day : t('不限日期','All dates')}
          {' · '}{page.edges.filter(e=>e.b!==e.entry).length}{t(' 条实体间关系，',' fact relations, ')}
          {page.edges.filter(e=>e.b===e.entry).length}{t(' 条引用。发布可跨页。',' mentions. Publications can span pages.')}</p>
        <MapView graph={page} inspect={inspect} t={t}/>
        {!!page.sources.length && <section className="group-timeline">
          <h2>{t('本页时间线','Timeline for this page')}</h2>
          <ol>{page.sources.map(s=><li key={s.id}>
            <button className="kg-link" onClick={()=>inspect(s.id)}>{sourceTitle(s.id)} · v{s.revision}</button>
            {times(s)}
          </li>)}</ol>
        </section>}
        {(filter.offset>0 || page.next_offset!=null) && <div className="kg-tools">
          <button disabled={!filter.offset} onClick={()=>search(filter.q,Math.max(0,filter.offset-8))}>
            <ChevronLeft size={16}/>{t('上一页','Previous')}</button>
          <button disabled={page.next_offset==null} onClick={()=>search(filter.q,page.next_offset!)}>
            {t('下一页','Next')}<ChevronRight size={16}/></button>
        </div>}
      </>}
  </section>
}
