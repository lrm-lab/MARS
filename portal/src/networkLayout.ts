import type { Network, Vertex } from './hostedNetwork'

export type Point = {x:number; y:number}
type Dot = Point & {node:Vertex; links:Set<Dot>; r:number; dx:number; dy:number}
type Box = Point & {w:number; h:number}
const clamp=(v:number,max:number)=>Math.max(-max,Math.min(v,max))

// Give disconnected groups separate rectangles, then balance spring lengths
// within each one. The layout never supplies an edge or a semantic category.
function settle(group:Dot[], box:Box) {
  const {x,y,w,h}=box
  const cx=x+w/2, cy=y+h/2
  const k=Math.min(85,Math.sqrt(w*h/group.length)*.69)
  const pad=Math.min(25,w*.21,h*.21)
  group.forEach((p,i)=>{
    const a=i*2.39996+group[0].node.title.length*.7
    const r=Math.sqrt(i/group.length)*.44
    p.x=cx+r*w*Math.cos(a)
    p.y=cy+r*h*Math.sin(a)
  })
  for (let step=0;step<95;step++) {
    for (let i=0;i<group.length;i++) {
      const p=group[i]
      for (let j=0;j<i;j++) {
        const q=group[j], dx=p.x-q.x, dy=p.y-q.y
        const d=Math.max(1,Math.hypot(dx,dy))
        const force=k*k*.21/(d*d)
        p.dx+=dx*force; p.dy+=dy*force
        q.dx-=dx*force; q.dy-=dy*force
      }
      for (const q of p.links) {
        const dx=q.x-p.x, dy=q.y-p.y
        const force=(Math.hypot(dx,dy)/k-.58)*.52
        p.dx+=dx*force; p.dy+=dy*force
      }
    }
    for (const p of group) {
      const speed=k*(.18-step*.00185)
      p.x=cx+clamp(p.x-cx+clamp((p.dx+(cx-p.x)*.13)*.35,speed),w/2-pad)
      p.y=cy+clamp(p.y-cy+clamp((p.dy+(cy-p.y)*.13)*.35,speed),h/2-pad)
      p.dx=p.dy=0
    }
  }
}

function pack(groups:Dot[][], box:Box) {
  if (!groups.length) return
  if (groups.length===1) return settle(groups[0],box)
  const total=groups.reduce((a,g)=>a+g.length,0)
  let count=groups[0].length, i=1
  while (i<groups.length-1 && count+groups[i].length/2<total/2) count+=groups[i++].length
  const {x,y,w,h}=box
  const dw=w*count/total, dh=h*count/total
  pack(groups.slice(0,i),w>h ? {...box,w:dw} : {...box,h:dh})
  pack(groups.slice(i),w>h ? {...box,x:x+dw,w:w-dw} : {...box,y:y+dh,h:h-dh})
}

export function layout(graph:Network,w:number,h:number) {
  const dots=new Map<string,Dot>()
  for (const node of graph.nodes) dots.set(node.id,{node,x:0,y:0,dx:0,dy:0,r:0,links:new Set()})
  for (const {a,b} of graph.edges) {
    const p=dots.get(a)!, q=dots.get(b)!
    p.links.add(q); q.links.add(p)
  }
  const groups:Dot[][]=[], seen=new Set<Dot>()
  const size=Math.max(.52,Math.min(1,Math.sqrt(w*h/Math.max(1,dots.size))/58))
  const sorted=[...dots.values()].sort((a,b)=>b.links.size-a.links.size ||
    a.node.collection.localeCompare(b.node.collection) || a.node.id.localeCompare(b.node.id))
  for (const p of sorted) {
    p.r=size*(p.node.collection==='entity'?6+Math.min(7,p.links.size):6)
    if (seen.has(p)) continue
    const group=[p]
    seen.add(p)
    for (const d of group) for (const n of d.links) if (!seen.has(n)) {seen.add(n);group.push(n)}
    groups.push(group)
  }
  pack(groups.sort((a,b)=>b.length-a.length),{x:0,y:0,w,h})
  return {dots,sorted}
}

// Prefer readable titles over painting colliding labels. Every node remains
// selectable by name in the adjacent keyboard-accessible list.
export function labels(points:(Point & {dot:Dot})[], active:string, w:number,h:number,zoom:number) {
  const result=new Map<string,Point & {text:string}>()
  const busy=points.map(({x,y,dot})=>({x,y,w:dot.r+3,h:dot.r+3}))
  const chosen=points.find(p=>p.dot.node.id===active)?.dot
  const rank=(p:Dot)=>p===chosen?2:chosen?.links.has(p)?1:0
  for (const {x,y,dot} of points.slice().sort((a,b)=>rank(b.dot)-rank(a.dot))) {
    if (x<0 || y<0 || x>w || y>h || (chosen && !rank(dot))) continue
    if (!chosen && dot.node.collection==='publication' && zoom<1.65 && points.length>10) continue
    const chars=Array.from(dot.node.title)
    const text=chars.length>10 ? chars.slice(0,9).join('')+'…':dot.node.title
    const half=Array.from(text).reduce((s,c)=>s+(/[\x00-\x7F]/.test(c)?4.6:6.8),4)
    const r=dot.r+4
    for (const [dx,dy] of [[0,r+11],[0,-r-11],[half+r,0],[-half-r,0]]) {
      const left=Math.max(half+2,Math.min(w-half-2,x+dx)),top=y+dy
      if (top<10 || top>h-10 || busy.some(b=>Math.abs(b.x-left)<half+b.w && Math.abs(b.y-top)<10+b.h)) continue
      result.set(dot.node.id,{x:left,y:top,text})
      busy.push({x:left,y:top,w:half,h:10})
      break
    }
    // Keep the main hub identifiable on narrow displays even where the
    // labels for adjacent nodes must yield to it.
    if (!result.has(dot.node.id) && (dot===chosen || (!chosen && dot.links.size>=6))) {
      const cx=Math.max(half+2,Math.min(w-half-2,x))
      const cy=y<h/2?y+r+9:y-r-9
      if (!Array.from(result.values()).some(p=>Math.abs(p.y-cy)<20 && Math.abs(p.x-cx)<half+70)) {
        result.set(dot.node.id,{x:cx,y:cy,text})
        busy.push({x:cx,y:cy,w:half,h:10})
      }
    }
  }
  return result
}
