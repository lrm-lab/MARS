import { ApiError, spacesPath, type PanelProps } from './api'
import { uuid } from './launch'

export type Vertex = { id:string; title:string; collection:'entity'|'publication' }
export type Edge = { a:string; b:string; relation:string; entry:string }
export type Source = {
  id:string; revision:number; space:string
  event_time:string|null; recorded_at:string; effective_at:string
}
export type Filter = {q:string; axis:'recorded'|'event'; day:string}
export type Picked = {id:string; revision?:number}
type Page = {space:string; sources:Source[]; nodes:Vertex[]; edges:Edge[]; next_offset:number|null}
export type Network = {
  nodes:Vertex[]; edges:Edge[]; sources:Map<string,Source>; lookup:Map<string,Vertex>
  partial:boolean; pages:number; detail?:{id:string;body:string}
}
const limit=16
const validTime=(value:string)=>typeof value==='string' && Number.isFinite(Date.parse(value))
function requireMatch(ok:boolean) {
  if (!ok) throw new ApiError(409)
}

export function target(search:string):Picked|undefined {
  if (!search) return
  const params=new URLSearchParams(search)
  const id=params.get('entry')??'', revision=params.get('revision')??''
  requireMatch(params.size===2 && id===id.toLowerCase() && uuid.test(id) && /^[1-9]\d*$/.test(revision) && Number.isSafeInteger(+revision))
  return {id,revision:+revision}
}

// Validate each page independently. A fact must cite a publication which
// actually mentions both endpoints on that page, even across a page boundary.
function merge(graph:Network,page:Page,space:string,keys:Set<string>) {
  const {nodes,edges,sources,next_offset}=page
  requireMatch(page.space===space && sources.length<=8 && nodes.length<=24 && edges.length<=24 &&
    (next_offset===null || (next_offset===(graph.pages+1)*8 && sources.length>0)))
  const ids=new Set<string>()
  for (const s of sources) {
    requireMatch(s.space===space && uuid.test(s.id) && Number.isSafeInteger(s.revision) && s.revision>0 &&
      validTime(s.recorded_at) && validTime(s.effective_at) && (s.event_time===null || validTime(s.event_time)))
    const prev=graph.sources.get(s.id)
    if (prev) requireMatch(prev.revision===s.revision && prev.recorded_at===s.recorded_at &&
      prev.event_time===s.event_time && prev.effective_at===s.effective_at)
    graph.sources.set(s.id,s)
    ids.add(s.id)
  }
  const entities=new Set<string>(), publications=new Set<string>()
  for (const n of nodes) {
    requireMatch(typeof n.title==='string' && (n.collection==='entity' ?
      n.id.startsWith('entity:') && n.id.length>7 : n.collection==='publication' && ids.has(n.id)))
    if (n.collection==='entity') entities.add(n.id)
    else publications.add(n.id)
    const prev=graph.lookup.get(n.id)
    if (!prev) graph.lookup.set(n.id,n)
    else if (n.collection==='publication') requireMatch(prev.title===n.title)
  }
  requireMatch(publications.size===ids.size)
  const mentions=new Set(edges.filter(e=>e.b===e.entry && e.relation==='mentions')
    .map(e=>JSON.stringify([e.a,e.entry])))
  for (const e of edges) {
    const cited=(id:string)=>entities.has(id) && mentions.has(JSON.stringify([id,e.entry]))
    requireMatch(ids.has(e.entry) && typeof e.relation==='string' && !!e.relation &&
      cited(e.a) && (e.b===e.entry ? e.relation==='mentions' : cited(e.b)))
    const key=JSON.stringify([e.a,e.b,e.relation,e.entry])
    if (!keys.has(key)) {keys.add(key); graph.edges.push(e)}
  }
  for (const id of entities) requireMatch(edges.some(e=>e.a===id && e.b===e.entry))
  graph.pages++
  graph.partial=next_offset!==null
}

export class OutsideLimit extends Error {}
export async function loadNetwork(request:PanelProps['request'],space:string, filter:Filter,
  pick:Picked|undefined,signal:AbortSignal,progress:(count:number)=>void):Promise<Network> {
  const root=spacesPath+'/'+encodeURIComponent(space)+'/graph'
  const params=new URLSearchParams({q:filter.q,axis:filter.axis})
  if (filter.day) {
    const end=new Date(filter.day+'T23:59:59.999')
    params.set('until',end.toISOString().replace('.999Z','.999999Z'))
  }
  const read=async(offset:number)=>{
    signal.throwIfAborted()
    params.set('offset',String(offset))
    return request<Page>(root+'?'+params,{signal})
  }
  const graph:Network={nodes:[],edges:[],sources:new Map(),lookup:new Map(),partial:false,pages:0}
  const keys=new Set<string>(), pages:string[]=[]
  do {
    const page=await read(graph.pages*8)
    merge(graph,page,space,keys)
    pages.push(JSON.stringify(page))
    if (graph.partial) progress(graph.pages)
  } while (graph.partial && graph.pages<limit)
  graph.nodes=Array.from(graph.lookup.values())
  if (pick) {
    const node=graph.lookup.get(pick.id)
    if (!node && graph.partial) throw new OutsideLimit()
    requireMatch(!!node)
    const s=graph.sources.get(pick.id)
    if (s) {
      requireMatch(s.revision===pick.revision)
      const hit=await request<{space:string;id:string;revision:number;body:string;title:string}>(
        root+'/'+encodeURIComponent(s.id)+'?revision='+s.revision,{signal})
      requireMatch(hit.space===space && hit.id===s.id && hit.revision===s.revision &&
        hit.title===node?.title && typeof hit.body==='string')
      graph.detail={id:s.id,body:hit.body}
    } else requireMatch(pick.revision===undefined)
  }
  // Offset pagination has no server snapshot. Re-read before showing an
  // assembled result, including pages that did not share a publication ID.
  if (graph.pages>1 || pick) {
    for (let i=pages.length-1;i>=0;i--) requireMatch(JSON.stringify(await read(i*8))===pages[i])
  }
  signal.throwIfAborted()
  return graph
}
