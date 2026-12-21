import {ApiError, spacesPath, type PanelProps} from './api'
import {uuid} from './launch'

export type Key={id:string; version:number}
export type Target=Key & {paragraph:number}
type Row=Target & {title:string; excerpt:string}
type Matches={items:(Row & {page?:number;related:boolean})[];limited:boolean}
export type Evidence={space:string;documents:Matches;memories:Matches}
type Page={items:Row[]; next_offset:number|null; total_documents:number}
export type Document=Key & {pdf?:true;title:string; paragraphs:{paragraph:number;text:string}[]}
type Citation={available:false} | (Target & {available:true; title:string})
type Memory=Key & {title:string; space:string; excerpt?:string; body?:string}
type Passage=Target & {space:string;title:string;text:string}
type Choices={items:Memory[];next_offset:number|null}
type Search={q:string;offset:number}
export const start:Search={q:'',offset:0}
export type View=
  | ({kind:'list'} & Search)
  | {kind:'lookup';q:string}
  | {kind:'passage';note:Target}
  | {kind:'read';target:Target;memory?:Key}
  | {kind:'edit';target?:Target}
  | {kind:'withdraw';target:Target}
  | {kind:'refs';memory:Key}
  | ({kind:'pick';target:Target;memory?:Key} & Search)

export type Snapshot={
  evidence?:Evidence; passage?:Passage; page?:Page; doc?:Document; choices?:Choices; memory?:Memory; refs?:Citation[]; unavailable?:boolean
}
export const root=(id:string)=>spacesPath+'/'+encodeURIComponent(id)
const integer=(n:number)=>Number.isSafeInteger(n) && n>0
const valid=(key:Key)=>uuid.test(key.id) && integer(key.version)
const target=(key:Target)=>valid(key) && integer(key.paragraph)
const same=(a:Key,b:Key)=>a.id===b.id && a.version===b.version
function check(ok:unknown):asserts ok {if (!ok) throw new ApiError(409)}
function paging(items:unknown[],offset:number,next:number|null) {
  check(Array.isArray(items) && items.length<=10 && (next===null || (items.length===10 && next===offset+10)))
}
export async function capability({space,request}:PanelProps,signal:AbortSignal) {
  const info=await request<{space:string;counts:{library:number|null}}>(root(space.space)+'/documents?capability=1',{signal})
  check(space.owner && space.kind==='user' && info.space===space.space)
  const count=info.counts.library
  check(count===null || count===0 || integer(count))
  return count
}

// Authorization and current versions are checked on every navigation, including Back.
export async function readView(props:PanelProps,view:View,signal:AbortSignal):Promise<Snapshot>{
  const {space,request}=props
  const base=root(space.space)
  const docs=base+'/documents'
  if (await capability(props,signal)===null) return {unavailable:true}
  const data:Snapshot={}
  if (view.kind==='lookup') {
    if(!view.q)return {}
    const evidence=await request<Evidence>(docs,{method:'POST',body:JSON.stringify({action:'lookup',q:view.q}),signal})
    check(evidence.space===space.space)
    for(const group of [evidence.documents,evidence.memories]){
      check(typeof group.limited==='boolean' && Array.isArray(group.items) && group.items.length<=10 &&
        new Set(group.items.map(r=>r.id)).size===group.items.length &&
        group.items.every(r=>target(r) && typeof r.title==='string' && typeof r.excerpt==='string' &&
          typeof r.related==='boolean' && (r.page===undefined || (group===evidence.documents && r.page===r.paragraph))))
    }
    return {evidence}
  }
  if(view.kind==='passage'){
    const key=view.note
    check(target(key))
    const passage=await request<Passage>(docs,{method:'POST',body:JSON.stringify({action:'passage',...key}),signal})
    check(passage.space===space.space && same(key,passage) && typeof passage.title==='string' &&
      typeof passage.text==='string' && passage.paragraph===key.paragraph)
    return {passage}
  }
  if (view.kind==='list') {
    const page=await request<Page>(docs+'?'+new URLSearchParams({q:view.q,offset:String(view.offset)}),{signal})
    paging(page.items,view.offset,page.next_offset)
    check((page.total_documents===0 || integer(page.total_documents)) &&
      page.items.every(r=>target(r) && typeof r.title==='string' && typeof r.excerpt==='string') &&
      new Set(page.items.map(r=>view.q ? r.id+'/'+r.paragraph : r.id)).size===page.items.length)
    if (!view.q) check(page.items.length===Math.max(0,Math.min(10,page.total_documents-view.offset)))
    return {page}
  }
  if ('target' in view && view.target) {
    const key=view.target
    check(target(key))
    const single=view.kind==='pick' || (view.kind==='read' && view.memory)
    const doc=await request<Document>(docs+'/'+key.id+'?version='+key.version+(single?'&paragraph='+key.paragraph:''),{signal})
    check((doc.pdf===undefined || doc.pdf===true) && same(doc,key) && typeof doc.title==='string' && Array.isArray(doc.paragraphs) &&
      (single ? doc.paragraphs.length===1 : doc.paragraphs.length>=key.paragraph) &&
      doc.paragraphs.every((r,i)=>r.paragraph===(single?key.paragraph:i+1) && typeof r.text==='string'))
    data.doc=doc
  }
  if (view.kind==='pick' && !view.memory) {
    const choices=await request<Choices>(base+'/entries?'+new URLSearchParams({q:view.q,limit:'10',offset:String(view.offset)}),{signal})
    paging(choices.items,view.offset,choices.next_offset)
    check(choices.items.every(m=>valid(m) && m.space===space.space && typeof m.title==='string'))
    data.choices=choices
  }
  if ('memory' in view && view.memory) {
    const key=view.memory
    check(valid(key))
    const memory=await request<Memory>(base+'/entries/'+key.id,{signal})
    check(memory.space===space.space && same(key,memory) && typeof memory.title==='string' && typeof memory.body==='string')
    data.memory=memory
    if (view.kind!=='pick') {
      const refs=await request<{items:Citation[]}>(docs+'?memory='+key.id+'&memory_version='+key.version,{signal})
      check(Array.isArray(refs.items) && refs.items.every(r=>r.available===false ||
        (r.available===true && target(r) && typeof r.title==='string')))
      if (view.kind==='read') check(refs.items.some(r=>r.available && same(r,view.target) &&
        r.paragraph===view.target.paragraph && r.title===data.doc?.title))
      data.refs=refs.items
    }
  }
  signal.throwIfAborted()
  return data
}
