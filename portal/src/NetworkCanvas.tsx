import {useEffect,useLayoutEffect,useMemo,useRef,useState} from 'react'
import {Maximize, Minus, Plus} from 'lucide-react'
import type {Translate} from './api'
import type {Network} from './hostedNetwork'
import {labels,layout,type Point} from './networkLayout'

const home={x:0,y:0,z:1}
type View=typeof home
function transform(v:View,at:Point,scale:number,move:Point={x:0,y:0}) {
  const z=Math.min(6,Math.max(.6,v.z*scale))
  return {x:at.x+(v.x-at.x)*z/v.z+move.x,y:at.y+(v.y-at.y)*z/v.z+move.y,z}
}
function gesture(touches:Map<number,Point>) {
  const [a,b=a]=touches.values()
  return {x:(a.x+b.x)/2,y:(a.y+b.y)/2,d:Math.hypot(a.x-b.x,a.y-b.y)}
}
type Props={graph:Network; selection?:string; inspect:(id:string)=>void; t:Translate}
export default function NetworkCanvas({graph,selection,inspect,t}:Props) {
  const frame=useRef<HTMLDivElement>(null)
  const [size,resize]=useState({w:680,h:460})
  const {w,h}=size
  const [view,set]=useState(home)
  const touches=useRef(new Map<number,Point>())
  const moved=useRef(false)
  const [hover,highlight]=useState('')
  useLayoutEffect(()=>{
    const observer=new ResizeObserver(([{contentRect:r}])=>{
      if (r.width && r.height) {resize({w:r.width,h:r.height});set(home)}
    })
    observer.observe(frame.current!)
    return ()=>observer.disconnect()
  },[])
  useEffect(()=>{
    const el=frame.current!
    function wheel(e:WheelEvent) {
      e.preventDefault()
      const r=el.getBoundingClientRect()
      set(v=>transform(v,{x:e.clientX-r.left,y:e.clientY-r.top},Math.exp(-Math.sign(e.deltaY)*.16)))
    }
    el.addEventListener('wheel',wheel,{passive:false})
    return ()=>el.removeEventListener('wheel',wheel)
  },[])
  const {dots,sorted}=useMemo(()=>layout(graph,w,h),[graph,w,h])
  useLayoutEffect(()=>{
    if (!selection) return
    const dot=dots.get(selection)
    if (!dot) return
    set(v=>{
      const x=v.x+dot.x*v.z,y=v.y+dot.y*v.z
      return x<18||x>w-18||y<18||y>h-18?{...v,x:w/2-dot.x*v.z,y:h/2-dot.y*v.z}:v
    })
  },[selection,dots,w,h])
  const active=selection||hover
  const selected=dots.get(active)
  const point=({x,y}:Point)=>({x:x*view.z+view.x,y:y*view.z+view.y})
  const points=sorted.map(dot=>({dot,...point(dot)}))
  const visible=labels(points,active,w,h,view.z)
  const zoom=(scale:number)=>set(v=>transform(v,{x:w/2,y:h/2},scale))
  const reset=t('显示全图','Fit graph')
  return <div className="hg-stage">
    <div className="kg-viewport" ref={frame}>
      <svg width="100%" height="100%" aria-label={t('小组关系网络','Group network')}
        onPointerDown={e=>{
          if (e.button!==0) return
          const r=e.currentTarget.getBoundingClientRect()
          const target=e.target as Element
          target.setPointerCapture(e.pointerId)
          moved.current=touches.current.size>0
          touches.current.set(e.pointerId,{x:e.clientX-r.left,y:e.clientY-r.top})
        }}
        onPointerMove={e=>{
          const pointers=touches.current,old=pointers.get(e.pointerId)
          if (!old) return
          const r=e.currentTarget.getBoundingClientRect(),x=e.clientX-r.left,y=e.clientY-r.top
          if (!moved.current && Math.hypot(x-old.x,y-old.y)<4) return
          moved.current=true
          const before=gesture(pointers)
          pointers.set(e.pointerId,{x,y})
          const after=gesture(pointers)
          set(v=>transform(v,before,before.d?after.d/before.d:1,{x:after.x-before.x,y:after.y-before.y}))
        }}
        onLostPointerCapture={e=>touches.current.delete(e.pointerId)}
        onPointerUp={e=>touches.current.delete(e.pointerId)}
        onPointerCancel={e=>touches.current.delete(e.pointerId)}>
        {graph.edges.map(({a,b,entry,relation},i)=>{
          const p=point(dots.get(a)!),q=point(dots.get(b)!)
          const lit=!!active && (a===active||b===active||entry===active)
          return <line key={i} className={(b===entry?'hg-mention ':'')+(lit?'hg-active':active?'hg-fade':'')}
            x1={p.x} x2={q.x} y1={p.y} y2={q.y}><title>{entry===b?t('引用','Citation'):relation}</title></line>
        })}
        {points.slice().reverse().map(({x,y,dot})=>{
          const {id,title,collection}=dot.node, chosen=active===id, r=dot.r
          return <g key={id} data-kind={collection} data-selected={id===selection} transform={`translate(${x} ${y})`}
            opacity={selected && !chosen && !selected.links.has(dot) ? .28 : 1}
            tabIndex={0} role="button" aria-label={title} aria-pressed={id===selection}
            onMouseEnter={()=>highlight(id)} onMouseLeave={()=>highlight('')}
            onFocus={e=>{
              highlight(id)
              if (e.target.matches(':focus-visible') && (x<r||x>w-r||y<r||y>h-r))
                set(v=>({...v,x:w/2-dot.x*v.z,y:h/2-dot.y*v.z}))
            }} onBlur={()=>highlight('')}
            onKeyDown={e=>{if (e.key==='Enter'||e.key===' ') {e.preventDefault();inspect(id)}}}
            onClick={e=>{if (!moved.current || e.detail===0) inspect(id)}}>
            <title>{title}</title>
            <circle r={Math.max(r+4,10)} fill="transparent"/>
            {chosen && <circle className="hg-halo" r={r+5}/>}
            {collection==='entity'? <circle className="hg-entity" r={r}/> :
              <path className="hg-pub" d={`M0 -${r+1} L${r+1} 0 0 ${r+1} -${r+1} 0Z`}/>}
          </g>
        })}
        {Array.from(visible,([id,l])=><text key={id} textAnchor="middle" x={l.x} y={l.y+4}>{l.text}</text>)}
      </svg>
    </div>
    <div className="hg-zoom">
      <button aria-label={t('缩小','Zoom out')} disabled={view.z<=.6} onClick={()=>zoom(.8)}><Minus size={16}/></button>
      <output>{Math.round(view.z*100)}%</output>
      <button aria-label={t('放大','Zoom in')} disabled={view.z>=6} onClick={()=>zoom(1.25)}><Plus size={16}/></button>
      <button title={reset} aria-label={reset} onClick={()=>set(home)}><Maximize size={16}/></button>
    </div>
  </div>
}
