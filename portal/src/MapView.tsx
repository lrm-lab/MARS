import { useLayoutEffect, useRef, useState } from 'react'
import type { Translate } from './api'
import type { Graph, Inspect, Item } from './Timeline'
import './graph.css'

export function MapView({graph,inspect,t}:{graph:Graph;inspect:Inspect;t:Translate}) {
  const {nodes,edges} = graph
  const [active,setActive] = useState('')
  const labels:Record<string,string> = {mentions:t("提及","Mentions"),replaces:t('替代','Replaces'),challenges:t('分歧','Disputes'),
    confirms:t('印证','Confirms'),enriches:t('补充','Enriches')}
  const kind = (label:string) => label==='publication'?t('发布','Publication'):label==='entity'?t('实体','Entity'):label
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
  const panel = useRef<HTMLElement>(null)
  const [width,setWidth] = useState(920)
  useLayoutEffect(()=>{
    const observer = new ResizeObserver(([entry])=>setWidth(entry.contentRect.width))
    observer.observe(panel.current!)
    return ()=>observer.disconnect()
  },[])
  const cols = Math.min(5,Math.max(2,Math.floor(width/170)),Math.max(2,Math.ceil(Math.sqrt(order.length))))
  const points = new Map(order.map((n,i)=>{
    const row = Math.floor(i/cols)
    return [n.id,{x:100+180*(row%2 ? cols-1-i%cols : i%cols),y:54+98*row}]
  }))
  const caption = nodes.length+t(' 个节点 · ',' nodes · ')+edges.length+t(' 条关联',' links')
  return <section ref={panel} className="kg-map">
    <div className="kg-tools"><h2>{t('知识图谱','Knowledge graph')}</h2><small>{caption}</small></div>
    {!nodes.length ? <p>{t('没有符合条件的记忆。','No memories in this range.')}</p> : <>
      <select value="" aria-label={t('打开一条图谱记录','Open a graph record')} onChange={e=>inspect(e.target.value)}>
        <option value="" disabled>{t('打开一条图谱记录','Open a graph record')}</option>
        {nodes.map(n=><option value={n.id} key={n.id}>{n.title} · {kind(n.collection)}</option>)}
      </select>
      <div className="kg-viewport">
        <svg width={Math.min(width,cols*180+20)} viewBox={'0 0 '+(cols*180+20)+' '+(Math.ceil(nodes.length/cols)*98+8)}
          aria-label={caption}>
          {edges.map(({a,b,relation},i)=>{
            const start=points.get(a), end=points.get(b)
            return start && end && <line key={i} x1={start.x} y1={start.y} x2={end.x} y2={end.y}
              className={active===a||active===b?'kg-lit':''}><title>{Object.hasOwn(labels,relation)?labels[relation]:relation}</title></line>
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
              <text textAnchor="middle" className="kg-type" y={16}>{kind(n.collection)} · {degree.get(n.id)}</text>
            </g>
          })}
        </svg>
      </div>
      {!!edges.length && <details><summary>{t('查看关联','View links')}</summary>
        {edges.map((e,i)=><p key={i}><button className="kg-link" onClick={()=>inspect(e.a)}>{lookup.get(e.a)?.title}</button>
          → {Object.hasOwn(labels,e.relation)?labels[e.relation]:e.relation} → <button className="kg-link" onClick={()=>inspect(e.b)}>{lookup.get(e.b)?.title}</button></p>)}</details>}
    </>}
  </section>
}
