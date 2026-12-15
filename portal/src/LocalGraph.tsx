import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, X } from 'lucide-react'
import { Timeline, timeLabel, useRead, type Graph, type Inspect, type Item } from './Timeline'
import type { LocalProps } from './local-api'
import './graph.css'

type Entity = {key:string;name:string;aliases:string[];memories:Item[]}
type Overview = {
  entities:Entity[]
  relations:{subject_key:string;object_key:string;subject:string;object:string;relation:string;entry:string}[]
  evolution:{from:Item;to:Item;type:string}[]
}
export type RecordData = Item & {
  space:string; body:string; kind:string; tags:string[]; updated_at:string; created_at:string
  project:string; event_time:string; pinned:boolean; origin_quote?:string
  messages?:{id:string;text:string;role:string}[]
}
type Target = {id:string;message?:string}

function network(data:Graph, info:Overview, mention:string):Graph {
  const nodes = data.nodes.slice()
  const edges = data.edges.slice()
  const visible = new Set(nodes.map(n=>n.id))
  for (const entity of info.entities.slice(0,28)) {
    const id = 'entity:'+entity.key
    nodes.push({id,title:entity.name,collection:'entity'})
    visible.add(id)
    for (const m of entity.memories) if (visible.has(m.id)) edges.push({a:id,b:m.id,relation:mention})
  }
  for (const r of info.relations) edges.push({a:'entity:'+r.subject_key,b:'entity:'+r.object_key,relation:r.relation})
  for (const link of info.evolution) edges.push({a:link.from.id,b:link.to.id,relation:link.type})
  return {nodes,edges:edges.filter(e=>visible.has(e.a)&&visible.has(e.b))}
}

function MapView({graph,inspect,t}:{graph:Graph;inspect:Inspect;t:LocalProps['t']}) {
  const {nodes,edges} = graph
  const [active,setActive] = useState('')
  const labels:Record<string,string> = {replaces:t('替代','Replaces'),challenges:t('分歧','Disputes'),
    confirms:t('印证','Confirms'),enriches:t('补充','Enriches')}
  const degree = new Map(nodes.map(n=>[n.id,0]))
  const neighbors = new Set([active])
  for (const {a,b} of edges) {
    degree.set(a,(degree.get(a)??0)+1)
    degree.set(b,(degree.get(b)??0)+1)
    if (a===active) neighbors.add(b)
    if (b===active) neighbors.add(a)
  }
  // Pack connected components together, with the most connected records first.
  const placed = new Set<string>()
  const order:Item[] = []
  const lookup = new Map(nodes.map(n=>[n.id,n]))
  function visit(n:Item) {
    if (placed.has(n.id)) return
    placed.add(n.id)
    order.push(n)
    for (const {a,b} of edges) {
      const neighbor = lookup.get(a===n.id?b:b===n.id?a:'')
      if (neighbor) visit(neighbor)
    }
  }
  nodes.slice().sort((a,b)=>degree.get(b.id)!-degree.get(a.id)!).forEach(visit)
  const cols = Math.min(5,Math.max(2,Math.ceil(Math.sqrt(order.length))))
  const points = new Map(order.map((n,i)=>{
    const row = Math.floor(i/cols)
    return [n.id,{x:100+180*(row%2 ? cols-1-i%cols : i%cols),y:54+98*row}]
  }))
  const caption = nodes.length+t(' 个节点 · ',' nodes · ')+edges.length+t(' 条关联',' links')
  return <section className="kg-map">
    <div className="kg-tools"><h2>{t('知识图谱','Knowledge graph')}</h2><small>{caption}</small></div>
    {!nodes.length ? <p>{t('没有符合条件的记忆。','No memories in this range.')}</p> : <>
      <select value="" aria-label={t('打开一条图谱记录','Open a graph record')} onChange={e=>inspect(e.target.value)}>
        <option value="" disabled>{t('打开一条图谱记录','Open a graph record')}</option>
        {nodes.map(n=><option value={n.id} key={n.id}>{n.title} · {n.collection}</option>)}
      </select>
      <div className="kg-viewport">
        <svg width={cols*180+20} height={Math.ceil(nodes.length/cols)*98+8} aria-label={caption}>
          {edges.map(({a,b,relation},i)=>{
            const start=points.get(a), end=points.get(b)
            return start && end && <line key={i} x1={start.x} y1={start.y} x2={end.x} y2={end.y}
              className={active===a||active===b?'kg-lit':''}><title>{labels[relation]||relation}</title></line>
          })}
          {order.map(n=>{
            const {x,y} = points.get(n.id)!
            return <g key={n.id} transform={'translate('+x+' '+y+')'} data-kind={n.collection}
              className={active && !neighbors.has(n.id)?'kg-dim':''} tabIndex={0} role="button" aria-label={n.title}
              onFocus={()=>setActive(n.id)} onBlur={()=>setActive('')} onMouseEnter={()=>setActive(n.id)}
              onMouseLeave={()=>setActive('')} onClick={()=>inspect(n.id)} onKeyDown={e=>{
                if (e.key==='Enter'||e.key===' ') {e.preventDefault();inspect(n.id)}
              }}>
              <title>{n.title}</title><rect x="-74" y="-26" width="148" height="52" rx="13"/>
              <text textAnchor="middle" y={-2}>{Array.from(n.title).slice(0,9).join('')}{Array.from(n.title).length>9?'…':''}</text>
              <text textAnchor="middle" className="kg-type" y={16}>{n.collection} · {degree.get(n.id)}</text>
            </g>
          })}
        </svg>
      </div>
      {!!edges.length && <details><summary>{t('查看关联','View links')}</summary>
        {edges.map((e,i)=><p key={i}><button className="kg-link" onClick={()=>inspect(e.a)}>{lookup.get(e.a)?.title}</button>
          → {labels[e.relation]||e.relation} → <button className="kg-link" onClick={()=>inspect(e.b)}>{lookup.get(e.b)?.title}</button></p>)}</details>}
    </>}
  </section>
}

export function RecordView({ctx,target,inspect,changed,epoch,extra}:{
  ctx:LocalProps;target:Target;inspect:Inspect;changed:()=>void;epoch:number
  extra?:(record:RecordData)=>React.ReactNode
}) {
  const {space,request,t} = ctx
  const {data:item,failed,retry} = useRead(JSON.stringify([space,target.id,epoch]), async ()=>{
    const row = await request<RecordData>('entries/'+encodeURIComponent(target.id))
    if (row.space!==space || row.id!==target.id || (extra && row.collection!=='memories')) throw Error()
    return row
  },request)
  if (failed) return <p role="alert">{t('记录不可用','Record unavailable')} <button onClick={retry}>{t('重试','Retry')}</button></p>
  if (!item) return <p role="status">{t('正在加载…','Loading…')}</p>
  const message = item.messages?.find(m=>m.id===target.message)
  return <article className="kg-record">
    <h2>{item.title}</h2>
    <small>{[item.kind,item.project,...item.tags].filter(Boolean).join(' · ')}</small>
    <p className="kg-caption">{item.event_time && t('发生 ','Event ')+timeLabel(item.event_time)+' · '}
      {t('录入 ','Recorded ')}{timeLabel(item.created_at)}</p>
    {item.origin && <button className="kg-link" onClick={()=>inspect(item.origin!,item.origin_message)}>{t('查看来源','View source')}</button>}
    {item.origin_quote && <blockquote>{item.origin_quote}</blockquote>}
    {item.messages ? target.message && !message ? <p role="alert">{t('原始消息不可用','Source message unavailable')}</p>
      : (message?[message]:item.messages).map(m=><p className="kg-body" key={m.id}><b>{m.role}</b> · {m.text}</p>)
      : <p className="kg-body">{item.body}</p>}
    {!extra && <button className="kg-link" onClick={()=>ctx.open(item.collection,item.id)}>{t('打开完整记录','Open full record')}</button>}
    {extra?.(item)}
    {item.collection==='memories' && <Timeline key={item.id} ctx={ctx} entry={item.id} inspect={inspect} changed={changed} epoch={epoch}/>}
  </article>
}

export function Inspector({ctx,start,entities=[],close,changed,epoch}:{
  ctx:LocalProps;start:Target;entities?:Entity[];close:()=>void;changed:()=>void;epoch:number
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [stack,setStack] = useState([start])
  const target = stack[stack.length-1]
  const entity = entities.find(e=>'entity:'+e.key===target.id)
  const inspect:Inspect = (id,message)=>setStack(s=>[...s,{id,message}])
  const {t} = ctx
  useEffect(()=>{
    const node=dialog.current!
    node.showModal()
    return ()=>node.close()
  },[])
  useEffect(()=>{dialog.current!.scrollTop=0},[target])
  return <dialog className="kg-dialog" ref={dialog} aria-label={t('记录详情','Record details')}
    onCancel={e=>{e.preventDefault();close()}}>
    <div className="kg-tools">
      {stack.length>1 && <button onClick={()=>setStack(s=>s.slice(0,-1))}><ArrowLeft size={16}/>{t('返回','Back')}</button>}
      <button onClick={close}><X size={16}/>{t('关闭详情','Close details')}</button>
    </div>
    {entity ? <><h2>{entity.name}</h2><p>{entity.aliases.join(' · ')}</p>
      {entity.memories.map(item=><p key={item.id}><button className="kg-link" onClick={()=>inspect(item.id)}>{item.title}</button></p>)}</>
      : <RecordView ctx={ctx} target={target} inspect={inspect} changed={changed} epoch={epoch}/>}
  </dialog>
}

function GraphActions({overview,drafts}:{overview:Overview;drafts:unknown[]}) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(()=>{
    const host=ref.current!
    const {marsGraphActions} = window as typeof window & {
      marsGraphActions:(overview:Overview,drafts:unknown[],includeRelations:boolean)=>HTMLElement
    }
    host.replaceChildren(marsGraphActions(overview,drafts,false))
    return ()=>host.replaceChildren()
  },[overview,drafts])
  return <div ref={ref}/>
}

export default function LocalGraph(ctx:LocalProps) {
  return <GraphPage key={JSON.stringify([ctx.space,ctx.selected])} {...ctx}/>
}

function GraphPage(ctx:LocalProps) {
  const {space,request,t} = ctx
  const [epoch,bump] = useState(0)
  const [target,setTarget] = useState<Target|undefined>(ctx.selected ? {id:ctx.selected} : undefined)
  const inspect:Inspect = (id,message)=>setTarget({id,message})
  const changed = ()=>bump(x=>x+1)
  const {data,failed,retry} = useRead(JSON.stringify([space,epoch]),()=>Promise.all([
    request<Graph>('graph'),request<Overview>('knowledge'),request<unknown[]>('knowledge/drafts')
  ]),request)
  return <div className="kg kg-graph">
    <Timeline ctx={ctx} inspect={inspect} changed={changed} epoch={epoch} renderGraph={filtered=>{
      if (!filtered && failed) return <p role="alert">{t('图谱加载失败','Graph unavailable')} <button onClick={retry}>{t('重试','Retry')}</button></p>
      if (!filtered && !data) return <p role="status">{t('加载中…','Loading…')}</p>
      const graph = filtered ?? network(data![0],data![1],t('提及','Mentions'))
      return <>
        {filtered && <small>{t('当前筛选内最多显示 80 条记忆及其演进关系。','Showing up to 80 matching memories and their evolution.')}</small>}
        <MapView graph={graph} t={t} inspect={inspect}/>
        {!filtered && data && !!data[1].relations.length && <section>
          <h2>{t('实体关系','Entity relationships')}</h2>
          {data[1].relations.map((e,i)=><p key={i}>{e.subject} → {e.relation} → {e.object}
            <button className="kg-link" onClick={()=>inspect(e.entry)}>{t('查看证据','View evidence')}</button></p>)}
        </section>}
        {!filtered && data && <GraphActions overview={data[1]} drafts={data[2]}/>}
      </>
    }}/>
    {target && <Inspector start={target} ctx={ctx} entities={data?.[1].entities} close={()=>ctx.selected ? ctx.open('graph') : setTarget(undefined)} changed={changed} epoch={epoch}/>}
  </div>
}
