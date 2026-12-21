import {useEffect,useRef,useState} from 'react'
import {spacesPath,type PanelProps} from './api'
import {check,type Page} from './memory-data'
import {uuid} from './launch'

export type Ref={entry:string;revision:number}
export type Declaration={references?:Ref[]; change_kind?:'correction'|'update'; effective_at?:string}

export function ReferenceEditor({target,self,busy,refs,update,t,request,denied}:{
  target:string;self?:string;busy:boolean;refs:Ref[];update:(refs:Ref[])=>void;denied:(e:unknown)=>void
}&Pick<PanelProps,'request'|'t'>) {
  const [open,show]=useState(false)
  const [text,set]=useState('')
  const [page,display]=useState<Page>()
  const [error,fail]=useState(false)
  const [loading,wait]=useState(false)
  const active=useRef<AbortController>(null)
  useEffect(()=>()=>active.current?.abort(),[])
  async function find(offset=0) {
    active.current?.abort()
    const ctrl=active.current=new AbortController()
    wait(true);fail(false);display(undefined)
    try {
      const path=spacesPath+'/'+encodeURIComponent(target)+'/entries?published=1&'+
        new URLSearchParams({q:text.trim(),limit:'10',offset:String(offset)})
      const results=await request<Page>(path,{signal:AbortSignal.any([ctrl.signal,AbortSignal.timeout(10000)])})
      check(results,target,true)
      if(!ctrl.signal.aborted)display(results)
    } catch(e) {
      if(ctrl.signal.aborted)return
      if([401,403,404,412].includes((e as {status:number}).status)) denied(e)
      else fail(true)
    } finally {if(!ctrl.signal.aborted)wait(false)}
  }
  return <div className="pub-picker">
    {refs.map(({entry,revision})=><button disabled={busy} type="button" key={entry}
      onClick={()=>update(refs.filter(r=>r.entry!==entry))}>
      {t('移除','Remove')} · {entry} · v{revision}</button>)}
    <button type="button" disabled={busy} aria-expanded={open} onClick={()=>{
      show(!open)
      if (!open) void find()
      else {active.current?.abort();display(undefined)}
    }}>{open?t('收起依据','Hide sources'):t('选择同组依据','Choose group sources')} · {refs.length}/20</button>
    {open && <>
      <label>{t('搜索本组发布','Search publications')}
        <input type="search" maxLength={400} value={text} disabled={busy||loading}
          onChange={e=>{set(e.target.value);display(undefined)}}
          onKeyDown={e=>{if(e.key==='Enter'){e.preventDefault();void find()}}}/></label>
      <button type="button" disabled={busy||loading} onClick={()=>void find()}>{t('查找依据','Find sources')}</button>
      {loading && <small role="status">{t('核对中…','Checking…')}</small>}
      {error && <small role="alert">{t('无法核对，请重新查找。','Check failed. Search again.')}</small>}
      {page && <section>
        {!page.items.length && <small>{t('未找到发布记录','No publications found')}</small>}
        {page.items.map(row=>{
          const rev=row.provenance!.revision
          const old=refs.find(r=>r.entry===row.id)
          return <button type="button" key={row.id} disabled={busy || !uuid.test(row.id) ||
            row.id===self || old?.revision===rev || (!old && refs.length>=20)}
            onClick={()=>update([...refs.filter(r=>r.entry!==row.id),{entry:row.id,revision:rev}])}>
            {old && old.revision!==rev?t('改选当前版','Replace with current'):t('引用','Cite')} · {row.title} · v{rev} · {row.id.slice(0,8)} · {row.excerpt}
            {row.needs_review && <strong>{t('依据待核','Review needed')}</strong>}
          </button>
        })}
        {page.next_offset!=null && <button type="button" disabled={busy} onClick={()=>void find(page.next_offset!)}>
          {t('更多依据','More sources')}</button>}
      </section>}
    </>}
  </div>
}
