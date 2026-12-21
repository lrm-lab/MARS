import {useEffect, useRef, useState} from 'react'
import {ReferenceLink} from './ReferenceLink'
import {Link,useNavigate} from 'react-router'
import {ArrowLeft, ArrowUpRight, BookOpen, Boxes, ChevronRight, Library, MessagesSquare, Pin, RefreshCw} from 'lucide-react'
import {ApiError, spacesPath, type PanelProps, type User} from './api'
import './personal-overview.css'

const channels = ['personal','coforge-dm','product','development','other'] as const
type Source = typeof channels[number]
type Row = {id:string; title:string; version:number; updated_at:string; pinned:boolean; source:Source}
type Summary = {
  space:string; counts:{memories:number; topics:null; threads:null; library:number|null}
  sources:{source:Source; count:number}[]; items:Row[]; next_offset:number|null
}
type Filter = {source:Source|''; recent:boolean; offset:number}
type State = {page:Summary; body?:string; reloaded:boolean}
const initial:Filter = {source:'',recent:true,offset:0}
const positive = (n:number)=>Number.isSafeInteger(n) && n>0
const date = (iso:string)=>new Date(iso).toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'})
const total = (page:Summary,source:Filter['source'])=>source
  ? page.sources.find(s=>s.source===source)?.count ?? 0 : page.counts.memories

function validate(page:Summary,id:string,{source,offset}:Filter) {
  const {counts,sources,items,next_offset}=page
  if (page.space!==id || counts.topics!==null || counts.threads!==null || (counts.library!==null && counts.library!==0 && !positive(counts.library)) ||
      !(counts.memories===0 || positive(counts.memories)) ||
      new Set(sources.map(s=>s.source)).size!==sources.length ||
      sources.some(s=>!channels.includes(s.source) || !(s.count===0 || positive(s.count))) ||
      sources.reduce((sum,s)=>sum+s.count,0)!==counts.memories) throw Error()
  const length=total(page,source)
  if (offset && offset>=length) throw new ApiError(409)
  if (items.length!==Math.min(8,length-offset) || next_offset!==(offset+8<length ? offset+8 : null) ||
      new Set(items.map(r=>r.id)).size!==items.length ||
      items.some(r=>!r.id || typeof r.id!=='string' || typeof r.title!=='string' || !positive(r.version) ||
        typeof r.pinned!=='boolean' || !Number.isFinite(Date.parse(r.updated_at)) ||
        !sources.some(s=>s.source===r.source && s.count>0) || (source && r.source!==source))) throw Error()
}

export default function PersonalOverview({user,space,request,t,denySpace}:PanelProps & {
  denySpace:(user:User,id:string)=>void
}) {
  const navigate=useNavigate()
  const path=spacesPath+'/'+encodeURIComponent(space.space)
  const [filter,change]=useState(initial)
  const [selection,select]=useState<Row>()
  const [data,display]=useState<State>()
  const [error,fail]=useState<number>()
  const list=useRef<HTMLElement>(null)
  const focus=useRef(false)
  const recovering=useRef(false)
  function go(next:Filter,row?:Row,move=true) {
    display(undefined); fail(undefined); focus.current=move; recovering.current=false
    select(row); change({...next})
  }
  useEffect(()=>{
    if (data && focus.current) {focus.current=false; list.current?.focus()}
  },[data])
  useEffect(()=>{
    let pending:AbortController|undefined
    const query=new URLSearchParams({offset:String(filter.offset)})
    if (filter.source) query.set('source',filter.source)
    if (filter.recent) query.set('order','recent')
    const url=path+'/personal-overview?'+query
    async function load() {
      pending?.abort()
      const active=pending=new AbortController()
      const signal=AbortSignal.any([active.signal,AbortSignal.timeout(8000)])
      const summary=async()=>{
        const page=await request<Summary>(url,{signal})
        validate(page,space.space,filter)
        return page
      }
      try {
        const page=await summary()
        let body:string|undefined
        if (selection) {
          const row=page.items.find(r=>r.id===selection.id && r.version===selection.version)
          if (!row) throw new ApiError(409)
          try {
            const detail=await request<{space:string; id:string; version:number; body:string; title:string}>(
              path+'/entries/'+encodeURIComponent(row.id),{signal})
            if (detail.space!==space.space || detail.id!==row.id || detail.version!==row.version ||
                detail.title!==row.title || typeof detail.body!=='string') throw new ApiError(409)
            body=detail.body
          } catch (e) {
            if (signal.aborted || !(e instanceof ApiError) || e.status!==404) throw e
            display(undefined)
            await summary()
            throw new ApiError(409)
          }
        }
        if (!signal.aborted) {
          display({page,body,reloaded:recovering.current})
          recovering.current=false
        }
      } catch (e) {
        if (active.signal.aborted) return
        display(undefined); select(undefined)
        // A changing inventory invalidates both the selection and page offset.
        // One fresh first page is safe. Repeated conflicts require explicit retry.
        if (e instanceof ApiError && e.status===409 && !recovering.current) {
          recovering.current=true
          change({...initial})
          return
        }
        if (e instanceof ApiError && e.status===404) denySpace(user,space.space)
        fail(e instanceof ApiError ? e.status : 0)
      }
    }
    if (error!==undefined) return
    function offline() {pending?.abort(); display(undefined); select(undefined); fail(0)}
    load()
    const timer=setInterval(load,30000)
    window.addEventListener('focus',load)
    window.addEventListener('offline',offline)
    return ()=>{pending?.abort(); clearInterval(timer); window.removeEventListener('focus',load); window.removeEventListener('offline',offline)}
  },[user,space.space,path,request,filter,selection,error,denySpace])
  if (error!==undefined) return <section role="alert">
    <p>{error===409 ? t('记录或版本已变化，请刷新后重新核对。','Records have changed. Refresh to check the current version.')
      : t('个人总览加载失败，请重试。','Could not load your overview. Please try again.')}</p>
    <button onClick={()=>go(error===409 ? initial : filter)}><RefreshCw size={16}/>{t('重试','Retry')}</button></section>
  if (!data) return <p role="status">{t('正在核对个人记忆…','Checking your memories…')}</p>
  const {page,body}=data
  const {source,recent,offset}=filter
  const count=total(page,source)
  const names:Record<Source,string>={personal:t('个人记忆','Personal'),'coforge-dm':t('CoForge 私信','CoForge DM'),
    product:t('产品 Agent','Product Agent'),development:t('开发 Agent','Development Agent'),other:t('其他','Other')}
  const cards=[[BookOpen,t('长期记忆','Memories'),page.counts.memories],[Boxes,t('专题','Topics'),page.counts.topics],
    [MessagesSquare,t('对话','Conversations'),page.counts.threads],[Library,t('资料库','Library'),page.counts.library]] as const
  const current=page.items.find(r=>r.id===selection?.id)
  return <section className="ov po">
    <div className="ov-top"><span>{t('本人空间 · 当前可见记录','Your space · Current records')}</span>
      <button onClick={()=>go(filter,undefined,false)}><RefreshCw size={16}/>{t('刷新','Refresh')}</button></div>
    {data.reloaded && <p role="status">{t('记录已变化，已重新加载最近更新的第一页。','Records changed. The first page of recent updates has been reloaded.')}</p>}
    <div className="ov-metrics">{cards.map(([Icon,label,value])=>
      <button key={label} disabled={value===null} onClick={()=>Icon===Library ? navigate('../documents',{relative:'path'}) : go(initial)}>
        <span><Icon size={18}/>{label}</span>{value===null ? <small>{t('未提供','Unavailable')}</small>
        : <><strong>{value}</strong><ArrowUpRight size={18}/></>}</button>)}</div>
    <p className="ov-note">{page.counts.library!==null ?
      t('资料数按当前可读文档统计，同一份资料的多个段落只算一次。专题、对话和历史活动暂未提供。',
        'Each readable document counts once, even when several paragraphs match. Topics, conversations and activity history are unavailable.') : t('当前仅统计长期记忆。托管个人空间尚未开放专题、对话和资料库的读取接口，也未提供历史活动统计。',
      'The hosted personal API counts current memories only. Topics, conversations, library and activity history are unavailable.')}</p>
    <div className="ov-grid">
      <section className="ov-box ov-list" ref={list} tabIndex={-1}>
        {current && body!==undefined ? <article>
          <button onClick={()=>go(filter)}><ArrowLeft size={16}/>{t('返回列表','Back to list')}</button>
          <h2>{current.title}</h2><p>{names[current.source]} · v{current.version} · {date(current.updated_at)}</p>
          <p>{space.name} · {current.id}</p>
          <div className="ov-body">{body}</div>
          {page.counts.library!==null && <ReferenceLink id={current.id} version={current.version} t={t}/>}
        </article> : <>
          <div className="ov-top"><h2>{source ? names[source] : t('长期记忆','Memories')}</h2>
            <select aria-label={t('排序','Sort')} value={recent?'recent':'pinned'}
              onChange={e=>go({...filter,recent:e.target.value==='recent',offset:0})}>
              <option value="recent">{t('最近更新','Recently updated')}</option>
              <option value="pinned">{t('置顶优先','Pinned first')}</option>
            </select></div>
          <div className="po-pages"><small>{count ? (offset+1)+'–'+(offset+page.items.length)+' / '+count : t('暂无记录','No records')}</small>
            {source && <button onClick={()=>go({...filter,source:'',offset:0})}>{t('全部来源','All sources')}</button>}</div>
          {page.items.map(row=><button key={row.id} className="ov-row" onClick={()=>go(filter,row)}>
            <span><strong>{row.pinned && <Pin size={14} aria-label={t('置顶','Pinned')}/>} {row.title}</strong>
              <small>{names[row.source]} · v{row.version} · {date(row.updated_at)} · {row.id.slice(0,8)}</small></span><ChevronRight size={16}/></button>)}
          {count>8 && <div className="po-pages">
            <button disabled={!offset} onClick={()=>go({...filter,offset:offset-8})}>{t('上一页','Previous')}</button>
            <button disabled={page.next_offset===null} onClick={()=>go({...filter,offset:page.next_offset!})}>{t('下一页','Next')}</button>
          </div>}
        </>}
      </section>
      <div className="po-side">
        <section className="ov-box"><h2>{t('长期记忆来源','Memory sources')}</h2>
          <p>{t('按当前条数统计，未标来源归入个人记忆','Unlabelled records count as personal')}</p>
          {!page.counts.memories && <p>{t('暂无来源记录','No sources yet')}</p>}
          {page.sources.filter(s=>s.count>0).sort((a,b)=>b.count-a.count).map(s=><button className="po-source" key={s.source} aria-pressed={source===s.source}
            onClick={()=>go({...filter,source:s.source,offset:0})}>
            <span>{names[s.source]}<b>{s.count}</b></span><i><i style={{width:(s.count/page.counts.memories*100)+'%'}}/></i>
          </button>)}
        </section>
        <section className="ov-box"><h2>{t('连接器','Connectors')}</h2>
          <p>{t('这里暂不提供连接器的上次活动时间。设备授权只说明设备有哪些访问权限，无法判断设备当前是否在线。',
            'The last activity time for each connector is unavailable here. Device permissions show what a device can access. They do not show whether it is online.')}</p>
          <Link className="legacy" to="../clients" relative="path">{t('查看设备授权','View device permissions')}</Link>
        </section>
      </div>
    </div>
  </section>
}
