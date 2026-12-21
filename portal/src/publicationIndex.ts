import {ApiError, spacesPath, type PanelProps} from './api'
import {uuid} from './launch'

export type Axis = 'recorded'|'event'
type Ref = {id:string;revision:number}
type Stamp = Ref & {space:string; recorded_at:string; effective_at:string; event_time:string|null}
type Summary = {space:string;graph:'disabled'|'limited'|'ready';total:number;items:(Ref & {title:string;effective_at:string})[]}
type Page = {space:string;sources:Stamp[];nodes:{id:string;title:string;collection:string}[]
  edges:{entry:string;a:string;b:string;relation:string}[];next_offset:number|null}
export type Publication = Stamp & {title:string;entities:Map<string,string>;relations:Set<string>}
export type Snapshot = {rows:Publication[];more:boolean;next:number|null;index:string;limited:boolean;body?:string;stale:boolean}
export type IndexProps = PanelProps & {denyGroup?:(user:PanelProps['user'],id:string)=>void}

export function parseEntry(search:string) {
  const m=/^\?entry=([a-f0-9-]+)&revision=([1-9][0-9]*)$/.exec(search)
  return m && uuid.test(m[1]) && Number.isSafeInteger(+m[2]) ? {id:m[1],revision:+m[2]} : null
}

const validTime=(s:string)=>typeof s==='string' && Number.isFinite(Date.parse(s))
function append(rows:Map<string,Publication>,page:Page,group:string) {
  if(page.space!==group) throw Error()
  const nodes=new Map(page.nodes.map(n=>[n.id,n]))
  const current=new Set<string>()
  for(const s of page.sources) {
    const node=nodes.get(s.id)
    if(!uuid.test(s.id) || s.space!==group || !Number.isSafeInteger(s.revision) || s.revision<1 ||
        node?.collection!=='publication' || typeof node.title!=='string' || !validTime(s.recorded_at) ||
        !validTime(s.effective_at) || (s.event_time!==null && !validTime(s.event_time))) throw Error()
    const previous=rows.get(s.id)
    if(previous && (previous.revision!==s.revision || previous.title!==node.title ||
        previous.effective_at!==s.effective_at)) throw Error()
    if(!previous) rows.set(s.id,{...s,title:node.title,entities:new Map(),relations:new Set()})
    current.add(s.id)
  }
  for(const edge of page.edges) {
    const row=rows.get(edge.entry)
    const a=nodes.get(edge.a), b=nodes.get(edge.b)
    if(!row || !current.has(edge.entry) || a?.collection!=='entity' || !b) throw Error()
    row.entities.set(a.id,a.title)
    if(edge.b===row.id && edge.relation==='mentions') continue
    if(b.collection!=='entity') throw Error()
    row.entities.set(b.id,b.title)
    row.relations.add([a.title,edge.relation,b.title].join(' → '))
  }
}

export async function checkOverview({request,space,user,denyGroup}:Omit<IndexProps,'t'>,signal:AbortSignal) {
    const root=spacesPath+'/'+encodeURIComponent(space.space)
    try {
      const s=await request<Summary>(root+'/overview',{signal})
      if(s.space!==space.space || !['ready','limited'].includes(s.graph) ||
          !Number.isSafeInteger(s.total) || s.total<0 || s.items.length!==Math.min(s.total,200)) throw Error()
      return s
    } catch(err) {
      if(!signal.aborted && err instanceof ApiError && err.status===404) denyGroup?.(user,space.space)
      throw err
    }
}

// The graph pages by evidence. A single publication can span several pages.
export async function readIndex({request,space,user,denyGroup}:IndexProps,signal:AbortSignal,
  axis:Axis,day:string,pages:number,selected:Ref|null,prior?:Snapshot):Promise<Snapshot> {
  const root=spacesPath+'/'+encodeURIComponent(space.space)
  const overview=()=>checkOverview({request,space,user,denyGroup},signal)
  const first=await overview()
  const rows=new Map<string,Publication>()
  const params=new URLSearchParams({axis})
  if(day) params.set('until',new Date(day+'T23:59:59.999').toISOString().replace('.999Z','.999999Z'))
  const index=JSON.stringify([space.space,axis,day,first.total,first.items])
  // Reuse only if the full current ID/version list still matches.
  const resume=prior && first.total<=200 && prior.index===index && prior.next!==null
  if(resume) for(const row of prior.rows) rows.set(row.id,structuredClone(row))
  let offset:number|null=resume ? prior.next : 0
  for(let i=(offset??0)/8;(i<pages || (selected && !rows.has(selected.id) && i<25)) && offset!==null;i++) {
    params.set('offset',String(offset))
    let page:Page
    try {
      page=await request<Page>(root+'/graph?'+params,{signal})
    } catch(e) {
      if(e instanceof ApiError && e.status===404) await overview()
      throw e
    }
    append(rows,page,space.space)
    if(page.next_offset!==null && (page.next_offset!==offset+8 || !page.sources.length)) throw Error()
    offset=page.next_offset
  }
  const more=offset!==null
  if(!day && !more && rows.size!==first.total) throw Error()
  const visible=new Map(first.items.map(r=>[r.id,r]))
  for(const row of rows.values()) {
    const ref=visible.get(row.id)
    if((!ref && first.total<=200) || (ref && (ref.revision!==row.revision ||
      ref.title!==row.title || ref.effective_at!==row.effective_at))) throw Error()
  }
  let body:string|undefined
  const row=selected && rows.get(selected.id)
  if(row && row.revision===selected?.revision) {
    try {
      const d=await request<Ref & {space:string;body:string;title:string}>(
        root+'/graph/'+row.id+'?revision='+row.revision,{signal})
      if(d.id!==row.id || d.space!==row.space || d.revision!==row.revision ||
         d.title!==row.title || typeof d.body!=='string') throw Error()
      body=d.body
    } catch(e) {
      if(!(e instanceof ApiError && [404,409].includes(e.status))) throw e
      rows.delete(row.id)
    }
  }
  const last=await overview()
  if(last.total!==first.total || last.graph!==first.graph ||
      JSON.stringify(first.items)!==JSON.stringify(last.items)) throw Error()
  return {rows:[...rows.values()],more,next:offset,index,limited:first.graph==='limited',body,
    stale:!!selected && body===undefined}
}
