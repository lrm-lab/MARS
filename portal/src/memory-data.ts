import {uuid} from './launch'
import { ApiError, spacesPath, type PanelProps } from './api'
import { validateSummary, type Summary } from './Overview'

export const limit = 10
export type Entry = {
  id:string; space:string; title:string; excerpt?:string; body?:string
  source?:string; origin?:string; origin_message?:string; version?:number; updated_at?:string
  conflictsWith?:{id:string;revision:number}[]
  references?:{entry:string;revision:number;status:"current"|"changed"|"withdrawn";current_revision?:number}[]
  needs_review?:boolean; review_depth?:number; change_kind?:"correction"|"update"; effective_at?:string
  expired_document_reference?:boolean
  provenance?:{space:string; entry:string; revision:number}
}
export type Page = {items:Entry[]; next_offset:number|null; mode?:string; fallback?:string}
export type Results = {page:Page; evidence?:Entry[]; limited?:boolean; summary?:Summary; detail?:Entry}
export type Target = {id:string; revision?:number; original?:Entry}
const changed = () => new ApiError(409)
const valid = (value?:number) => Number.isSafeInteger(value) && value! > 0

function invalidEvidence(row:Entry) {
  if (row.references===undefined && row.needs_review===undefined && row.review_depth===undefined) return false
  const refs=row.references
  return !Array.isArray(refs) || refs.length>20 || new Set(refs.map(r=>r.entry)).size!==refs.length ||
    !Number.isSafeInteger(row.review_depth) || row.review_depth!<0 ||
    row.needs_review!==(row.review_depth!>0) || (row.needs_review && !refs.length) ||
    refs.some(r=>!uuid.test(r.entry) || !valid(r.revision) || r.entry===row.id ||
      (r.status==='current' ? r.current_revision!==undefined && r.current_revision!==r.revision :
        r.status==='changed' ? !valid(r.current_revision) || r.current_revision!<=r.revision :
          r.status!=='withdrawn' || r.current_revision!==undefined))
}

export function check(page:Page,space:string,shared:boolean) {
  if (!Array.isArray(page.items) || new Set(page.items.map(row=>row.id)).size!==page.items.length ||
      page.items.some(row=>{
        const p=row.provenance
        return !row.id || row.space!==space || typeof row.title!=='string' ||
          (shared ? p?.space!==space || p.entry!==row.id || !valid(p.revision) || invalidEvidence(row)
            : row.version!==undefined && !valid(row.version))
      })) throw changed()
}

export async function readResults({space,request}:PanelProps, filter:{q:string;offset:number},
    target:Target|undefined, signal:AbortSignal):Promise<Results> {
  const id=space.space, shared=space.kind==='shared', graph=shared && space.graph===true
  const base=spacesPath+'/'+encodeURIComponent(id)
  const list=base+'/entries?'+(shared?'published=1&':'')
  const params=new URLSearchParams({q:filter.q,limit:String(limit),offset:String(filter.offset)})
  const page=await request<Page>(list+params,{signal})
  check(page,id,shared)
  // The publication list deliberately omits dates. Match the authorized
  // overview by ID and revision, never by position or title alone.
  let summary:Summary|undefined
  if (graph || (shared && target && !target.original)) {
    summary=await request<Summary>(base+'/overview',{signal})
    validateSummary(summary,id)
    if (graph !== (summary.graph!=='disabled')) throw changed()
    for (const row of page.items) {
      const match=summary.items.find(item=>item.id===row.id)
      if (!match && summary.total===summary.items.length) throw changed()
      if (match && (match.revision!==row.provenance?.revision || match.title!==row.title)) throw changed()
    }
  }
  // Compare complete short publications only, never a search snippet.
  // Include neighbouring pages to avoid splitting peers at a page boundary.
  const evidence:Entry[]=[]
  let limited=false
  if (shared && !filter.q) {
    let offset=0
    while (offset<50) {
      const chunk=filter.offset===offset ? page :
        await request<Page>(list+'q=&limit=10&offset='+offset,{signal})
      check(chunk,id,true)
      for (const item of chunk.items) {
        if (evidence.some(other=>other.id===item.id)) throw changed()
        const match=page.items.find(other=>other.id===item.id)
        if (match && match.provenance?.revision!==item.provenance?.revision) throw changed()
        evidence.push(item)
      }
      limited=chunk.next_offset!=null
      if (!limited || chunk.items.length!==limit || chunk.next_offset!==offset+limit) break
      offset+=limit
    }
    for (const item of page.items)
      if (!evidence.some(r=>r.id===item.id)) evidence.push(item)
  }
  if(shared && filter.q) {
    // Search hits can contain only a fragment. Keep authorized version-bound
    // hints, without extracting rules from a partial quotation.
    for(const row of page.items)evidence.push(row)
  }
  const result={page,summary,evidence,limited}
  if (!target) return result
  const {original,revision}=target
  const key=encodeURIComponent(target.id)
  let row=page.items.find(r=>r.id===target.id)
  if (shared && !row && !original) row=evidence.find(r=>r.id===target.id)
  if (original && (!row || original.title!==row.title)) throw changed()
  if (!shared) {
    if (!original || !row || original.version!==row.version || original.updated_at!==row.updated_at) throw changed()
    const detail=await request<Entry>(base+'/entries/'+key,{signal})
    if (detail.space!==id || detail.id!==target.id || detail.title!==row.title ||
        (row.version!=null && detail.version!==row.version) ||
        (row.updated_at && detail.updated_at!==row.updated_at)) throw changed()
    return {page,detail}
  }
  const index=summary?.items.findIndex(item=>item.id===target.id) ?? -1
  const record=summary?.items[index]
  if (!valid(revision) || (row && row.provenance?.revision!==revision) ||
      (record && record.revision!==revision)) throw changed()
  // Only the publication graph offers a version-bound full body. The ordinary
  // group entry route may contain mutable text and must never be used here.
  if (!row && record) {
    const chunk=await request<Page>(list+'limit=1&offset='+index,{signal})
    check(chunk,id,true)
    row=chunk.items[0]
    if (row?.id!==target.id || row.provenance?.revision!==revision || row.title!==record.title) throw changed()
  }
  if (graph) {
    const hit=await request<{space:string;id:string;revision:number;title:string;body:string}>(
      base+'/graph/'+key+'?revision='+revision,{signal})
    if (hit.id!==target.id || hit.space!==id || hit.revision!==revision || typeof hit.body!=='string' ||
        typeof hit.title!=='string' || (record && record.title!==hit.title) || (row && hit.title!==row.title)) throw changed()
    return {...result,detail:{...row,id:hit.id,space:id,title:hit.title,body:hit.body,
      provenance:{entry:hit.id,space:id,revision:hit.revision}}}
  }
  if (!row) throw changed()
  return {...result,detail:row}
}
