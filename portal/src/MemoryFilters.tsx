import {versionRecorded} from './localInstant'
import { CalendarDays, ListFilter, Network, Tags } from 'lucide-react'
import type { Translate } from './api'
import type { Entry, Results } from './memory-data'
import type { Summary } from './Overview'

export function sourceLabel(item:Entry,t:Translate) {
  if (item.provenance) return t('小组发布','Group publication')
  const source=item.source
  if (!source) return t('个人记忆','Private memory')
  if (source.startsWith('dm-product-')) return t('产品 Agent','Product Agent')
  if (source.startsWith('dm-development-')) return t('开发 Agent','Development Agent')
  return source==='coforge-dm' ? t('个人私信','Direct messages') : t('其他来源','Other sources')
}

export function stamp(item:Entry,summary?:Summary) {
  const date=item.provenance ? summary?.items.find(r=>r.id===item.id &&
    r.revision===item.provenance?.revision)?.effective_at : item.updated_at
  return date && Number.isFinite(Date.parse(date)) ? date : undefined
}
export const day=(iso:string)=>new Date(iso).toLocaleDateString('sv-SE')
export function entities(id:string,summary?:Summary) {
  const refs=new Set(summary?.edges?.filter(edge=>edge.entry===id && edge.b===id).map(edge=>edge.a))
  return summary?.entities?.filter(entity=>refs.has(entity.id)) ?? []
}

export const empty = {tag:'',date:'',titles:false}
type Filter=typeof empty
export function facets({page,summary}:Results,shared:boolean,t:Translate,filter:Filter,q:string) {
  const tags=new Map<string,{id:string;title:string;count:number}>()
  const dates=new Set<string>()
  const visible=page.items.filter(row=>{
    const date=stamp(row,summary)
    if (date) dates.add(day(date))
    const keys=shared ? entities(row.id,summary) :
      [{id:sourceLabel(row,(cn,en)=>en), title:sourceLabel(row,t)}]
    for (const key of keys) tags.set(key.id,{...key,count:(tags.get(key.id)?.count ?? 0)+1})
    return (!filter.tag || keys.some(key=>key.id===filter.tag)) &&
      (!filter.date || (date && day(date)===filter.date)) &&
      (!filter.titles || row.title.toLowerCase().includes(q.toLowerCase()))
  })
  return {visible,options:[...tags.values()].sort((a,b)=>b.count-a.count),dates:[...dates].sort().reverse()}
}

export function MemoryFilters({options:choices,summary,shared,t,filter,change,q,search}:{
  options:ReturnType<typeof facets>;summary?:Summary;shared:boolean;t:Translate;filter:Filter;change:(f:Filter)=>void;q:string;search:(text:string)=>void
}) {
  const {options,dates}=choices
  const active=filter.tag || filter.date || filter.titles
  const keywords=options.filter(item=>item.count>1 && item.title!==q && item.title.length<=400).slice(0,4)
  return <div className="mem-filters">
    {(dates.length>0 || options.length>0 || q || active) && <div className="facet-head"><ListFilter size={17}/>{t('本页筛选','Filter this page')}
      {active && <button onClick={()=>change(empty)}>{t('重置','Reset')}</button>}</div>}
    {q && <button className="match-only" aria-pressed={filter.titles}
      onClick={()=>change({...filter,titles:!filter.titles})}>{t('本页仅标题匹配','Title matches on this page')}</button>}
    {dates.length>0 && <label><CalendarDays size={15}/>{shared?versionRecorded(t):t('更新日期','Updated')}
      <select value={filter.date} onChange={e=>change({...filter,date:e.target.value})}>
        <option value="">{t('全部日期','All dates')}</option>
        {dates.map(d=><option key={d}>{d}</option>)}
      </select>
    </label>}
    {!!options.length && <>
      <div className="facet-label"><Tags size={15}/>{shared?t('关联实体','Linked entities'):t('来源','Sources')}</div>
      <div className="facet-options">
        {options.map(item=><button key={item.id} aria-pressed={filter.tag===item.id}
          onClick={()=>change({...filter,tag:filter.tag===item.id?'':item.id})}>
          {item.title}<b>{item.count}</b></button>)}
      </div>
    </>}
    {shared && !!keywords.length && <div className="mem-clues">
      <h3><Network size={17}/>{t('关联线索','Connections')}</h3>
      <p>{t('用本页多次出现的实体搜索整个小组。','Search this group for entities shared by several results.')}</p>
      {keywords.map(item=><button key={item.id} onClick={()=>search(item.title)}>{item.title} ↗</button>)}
    </div>}
    {summary?.graph==='limited' && <p>{t('图谱汇总受限。日期仅覆盖总览已返回的当前版本。','Graph summary limited. Dates cover current versions returned by the overview only.')}</p>}
    {shared && !summary && <p>{t('此组只提供已发布摘录，未提供日期和关联实体。','Only published excerpts are available. Dates and entities are unavailable.')}</p>}
  </div>
}
