import { useEffect, useState } from 'react'
import { ArrowLeft, ChevronLeft, ChevronRight, Search } from 'lucide-react'
import { spacesPath, type PanelProps } from './api'
import { MapView } from './MapView'
import type { Graph } from './Timeline'

type Source = { id:string; revision:number; space:string }
type Page = Omit<Graph,'edges'> & { edges:(Graph['edges'][number] & {entry:string})[]; space:string; sources:Source[]; next_offset:number|null }
type Detail = Source & { title:string; body:string }

export default function HostedGraph({space,request,t}:PanelProps) {
  const [text,setText] = useState('')
  const [filter,setFilter] = useState({q:'',offset:0})
  const [page,setPage] = useState<Page>()
  const [selection,select] = useState<{id:string;revision?:number}>()
  const selected = selection?.id
  const [detail,setDetail] = useState<Detail>()
  const [error,setError] = useState(false)
  const url = spacesPath+'/'+encodeURIComponent(space.space)+'/graph'

  function search(q:string,offset=0) {
    setPage(undefined)
    setDetail(undefined)
    select(undefined)
    setError(false)
    setFilter({q,offset})
  }
  function inspect(id:string) {
    setDetail(undefined)
    select(id ? {id,revision:page?.sources.find(s=>s.id===id)?.revision} : undefined)
    setPage(undefined)
  }

  useEffect(()=>{
    const controller = new AbortController()
    const signal = controller.signal
    let busy = false
    async function refresh() {
      if (busy || signal.aborted) return
      busy = true
      try {
        const params = new URLSearchParams({q:filter.q, offset:String(filter.offset)})
        const data = await request<Page>(url+'?'+params,{signal})
        if (signal.aborted) return
        if (data.space!==space.space || data.sources.some(s=>s.space!==space.space || !Number.isSafeInteger(s.revision) || s.revision<1))
          throw Error()
        let record:Detail|undefined
        if (selected) {
          if (!data.nodes.some(n=>n.id===selected)) throw Error()
          const source = data.sources.find(s=>s.id===selected)
          if (source) {
            if (selection?.revision!==source.revision) throw Error()
            record = await request<Detail>(url+'/'+encodeURIComponent(source.id)+'?revision='+source.revision,{signal})
            if (record.id!==source.id || record.space!==space.space || record.revision!==source.revision) throw Error()
          }
        }
        if (!signal.aborted) {setPage(data); setDetail(record)}
      } catch {
        if (!signal.aborted) {
          controller.abort()
          setPage(undefined)
          setDetail(undefined)
          setText('')
          select(undefined)
          setError(true)
        }
      } finally {busy=false}
    }
    if (error) return
    refresh()
    const timer = window.setInterval(refresh,30000)
    window.addEventListener('focus',refresh)
    return ()=>{controller.abort();window.clearInterval(timer);window.removeEventListener('focus',refresh)}
  },[filter,selection,request,url,space.space,error])

  const node = page?.nodes.find(n=>n.id===selected)
  const linked = page?.edges.filter(e=>e.a===selected && page.sources.some(s=>s.id===e.b))
  function sourceTitle(id:string) {
    const nodes = page?.nodes ?? []
    const title = nodes.find(n=>n.id===id)?.title
    const same = nodes.filter(n=>n.collection==='publication' && n.title===title)
    if (same.length<2) return title
    const relation = page?.edges.find(e=>e.entry===id && e.b!==id && (e.a===selected || e.b===selected))
    const other = relation && nodes.find(n=>n.id===(relation.a===selected ? relation.b : relation.a))
    const short = id.slice(0,8)
    const code = same.some(n=>n.id!==id && n.id.startsWith(short)) ? id : short
    return [title,relation?.relation,other?.title,code].filter(Boolean).join(' · ')
  }
  const hint = t('查询实体、关系或发布内容','Find entities, relations or publications')
  return <section className="kg">
    <form className="kg-tools" role="search" onSubmit={e=>{e.preventDefault();search(text.trim())}}>
      <input type="search" aria-label={hint} placeholder={hint} value={text} maxLength={160} onChange={e=>setText(e.target.value)}/>
      <button><Search size={16}/>{t('查询','Search')}</button>
    </form>
    <small>{t('仅展示本组当前已发布的结论。选择节点查看出处。','Current publications in this group only. Select a node to inspect its source.')}</small>
    {error ? <p role="alert">{t('图谱或出处已变化，或访问权限已失效。请重新查询。','Graph, source or access changed. Search again.')}</p>
      : !page ? <p role="status">{t('正在加载…','Loading…')}</p>
      : node ? <article className="kg-focus" aria-live="polite">
        <button onClick={()=>inspect('')}><ArrowLeft size={16}/>{t('返回图谱','Back to graph')}</button>
        <h2>{node.title}</h2>
        {node.collection==='entity' ? <>
          <h3>{t('关联发布','Sources')}</h3>
          {linked?.map(e=><button className="kg-link" key={e.b} onClick={()=>inspect(e.b)}>
            {sourceTitle(e.b)} · v{page.sources.find(s=>s.id===e.b)?.revision}
          </button>)}
        </> : detail ? <>
          <small>{t('发布记录','Publication')} · {detail.id} · v{detail.revision}</small>
          <p className="kg-body">{detail.body}</p>
        </> : <p>{t('正在核对出处…','Checking source…')}</p>}
      </article> : <>
        <MapView graph={page} inspect={inspect} t={t}/>
        {(filter.offset>0 || page.next_offset!=null) && <div className="kg-tools">
          <button disabled={!filter.offset} onClick={()=>search(filter.q,Math.max(0,filter.offset-8))}>
            <ChevronLeft size={16}/>{t('上一页','Previous')}</button>
          <button disabled={page.next_offset==null} onClick={()=>search(filter.q,page.next_offset!)}>
            {t('下一页','Next')}<ChevronRight size={16}/></button>
        </div>}
      </>}
  </section>
}
