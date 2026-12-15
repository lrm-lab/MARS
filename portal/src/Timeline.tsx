import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { LocalProps } from './local-api'

export type Item = { id:string; title:string; collection:string; origin?:string; origin_message?:string }
export type Graph = { nodes:Item[]; edges:{ a:string; b:string; relation:string }[] }
type Evidence = Item & { value:string; quote:string; run_id:string }
type Step = Evidence & {
  basis:string; event_time:string; recorded_at:string; status:'current'|'historical'|'disputed'
}
type Conflict = { id:string; revision:string; older:Evidence; newer:Evidence; resolution:string; cycle?:boolean }
type Fact = { id:string; entity:string; property:string; scope:string; project:string; values:string[]
  events:Step[]; disputed:boolean; conflicts:Conflict[] }
type Page = { items:Fact[]; total:number; graph?:Graph }
type Context = Pick<LocalProps,'space'|'t'|'request'|'api'>
export type Inspect = (id:string, message?:string)=>void

// Do not render a previous result during the first render of a new key.
// The request helper also checks the lifetime of the surrounding space.
export function useRead<T>(key:string, read:()=>Promise<T>, scope:Context['request']) {
  const [state,setState] = useState<{key:string; data?:T; failed?:boolean}>()
  const [reload,retry] = useState(0)
  useEffect(()=>{
    let alive = true
    setState(undefined)
    read().then(data=>{ if (alive) setState({key,data}) })
      .catch(()=>{ if (alive) setState({key,failed:true}) })
    return ()=>{ alive=false }
  },[key,reload,scope])
  return { ...(state?.key === key ? state : {}), retry:()=>retry(x=>x+1) }
}

export function timeLabel(value?:string) {
  return value ? new Date(value).toLocaleString() : '—'
}

function Review({ctx,pair,inspect,changed}:{ctx:Context;pair:Conflict;inspect:Inspect;changed:()=>void}) {
  const {t,api,space} = ctx
  const [choice,setChoice] = useState(pair.resolution)
  const [preview,setPreview] = useState('')
  const [failed,setFailed] = useState(false)
  const [saving,setSaving] = useState(false)
  const id = useRef(0)
  useEffect(()=>()=>{ id.current++ },[])
  async function decide(resolution:string, commit=false) {
    const ticket = ++id.current
    setFailed(false)
    setPreview('')
    if (commit) setSaving(true)
    else setChoice(resolution)
    try {
      const result = await api<{disputed:boolean;values:string[]}>('conflicts/'+encodeURIComponent(pair.id),
        {method:'PATCH',data:{space,revision:pair.revision,resolution,preview:!commit}})
      if (ticket !== id.current) return
      if (commit) changed()
      else setPreview((result.disputed ? t('仍需核对','Still disputed') : t('保存后采用','After saving'))+' · '+result.values.join(' / '))
    } catch { if (ticket===id.current) setFailed(true) }
    finally { if (ticket===id.current) setSaving(false) }
  }
  return <div className="kg-review">
    {pair.cycle && <p role="alert">{t('旧判断形成循环，请重新核对。','Review the circular decision.')}</p>}
    {[pair.older,pair.newer].map((side,index)=><p key={side.id}>
      {index?t('较新','Later'):t('较早','Earlier')} · {side.value}{' '}
      <button className="kg-link" onClick={()=>inspect(side.id)}>{side.title}</button>
    </p>)}
    <div className="kg-tools">
      <select aria-label={t('处理方式','Resolution')} disabled={saving} value={choice} onChange={e=>decide(e.target.value)}>
        <option value="open">{t('待核对','Open')}</option>
        <option value="newer_current">{t('采用较新记忆','Use later record')}</option>
        <option value="older_current">{t('保留较早记忆','Keep earlier record')}</option>
        <option value="separate_contexts">{t('分别适用','Separate contexts')}</option>
      </select>
      <button disabled={saving || !preview} onClick={()=>decide(choice,true)}>{t('保存判断','Save decision')}</button>
      {(pair.resolution!=='open'||pair.cycle) && <button disabled={saving} onClick={()=>decide('open',true)}>{t('撤销判断','Undo decision')}</button>}
    </div>
    {failed ? <p role="alert">{t('无法保存或预览，请重新加载当前记录。','Cannot save or preview. Reload this record.')}</p>
      : <p role="status">{preview}</p>}
  </div>
}

export function Timeline({ctx,inspect,entry='',renderGraph,changed,epoch=0}:{
  ctx:Context; inspect:Inspect; entry?:string; renderGraph?:(graph?:Graph)=>ReactNode; changed:()=>void; epoch?:number
}) {
  const {space,t,request} = ctx
  const [axis,setAxis] = useState('event')
  const [day,setDay] = useState('')
  const [q,setQ] = useState('')
  const [offset,setOffset] = useState(0)
  const [selected,select] = useState('')
  const end = new Date(day+'T23:59:59.999')
  const query = {axis,entry,q,offset,until:day && Number.isFinite(+end) ? end.toISOString().replace('.999Z','.999999Z') : ''}
  const {data,failed,retry} = useRead(JSON.stringify([space,query,epoch]),()=>request<Page>('timeline',query),request)
  const fact = data?.items.find(f=>f.id===selected) ?? data?.items[0]
  const labels = {current:t('现行','Current'),historical:t('已替代','Replaced'),disputed:t('待核对','Disputed')}
  const scope = (f:Fact)=>[...new Set([f.project,f.scope].filter(Boolean))].join(' · ')
  const title = (f:Fact)=>f.entity+' · '+f.property
  return <section className="kg-time" aria-label={t('记忆时间线','Memory timeline')}>
    <div className="kg-tools"><h2>{t('记忆时间线','Memory timeline')}</h2>
      {data && <small>{data.total} {t('项事实',data.total===1?'fact':'facts')}</small>}</div>
    <div className="kg-tools">
      {!entry && <input type="search" aria-label={t('筛选时间线','Filter timeline')} value={q}
        placeholder={t('事项、项目或值','Fact, project or value')} onChange={e=>{setQ(e.target.value);setOffset(0)}}/>}
      <select aria-label={t('回看视角','Time axis')} value={axis} onChange={e=>{setAxis(e.target.value);setOffset(0)}}>
        <option value="event">{t('按发生时间','Event time')}</option>
        <option value="recorded">{t('按录入时间','Recorded time')}</option>
      </select>
      <input type="date" aria-label={t('截至日期','As of')} value={day} onChange={e=>{setDay(e.target.value);setOffset(0)}}/>
      {day && <button onClick={()=>{setDay('');setOffset(0)}}>{t('回到现在','Today')}</button>}
    </div>
    <p className="kg-caption">{axis==='recorded'
      ? t('按录入时间回看，排除后来编辑的记录。只计入当时有时间戳的判断。','Excludes later edits and decisions not timestamped by that date.')
      : t('按发生时间回看，包含补录与后来判断。未填写时参考原消息或录入时间。','Includes late entries and later decisions. Falls back to the source or recording time.')}
      {day && t(' 截至本地当日结束。',' Through end of local day.')}</p>
    {failed ? <p role="alert">{t('无法加载时间线','Timeline unavailable')} <button onClick={retry}>{t('重试','Retry')}</button></p>
      : !data ? <p role="status">{t('加载中…','Loading…')}</p> : <>
      {!fact ? <p>{t('这个范围内没有可回看的事实。','No facts in this range.')}</p> :
        <div className={'kg-fields'+(data.items.length>1?' kg-many':'')}>
          {data.items.length>1 && <div className="kg-facts">
            {data.items.map(f=><button key={f.id} aria-pressed={f.id===fact.id} onClick={()=>select(f.id)}>
              <b>{title(f)}</b><span>{f.values.join(' / ')}</span><small>{scope(f)}</small>
            </button>)}
          </div>}
          <div className="kg-focus">
            <small>{title(fact)} · {scope(fact)}</small>
            <h3>{fact.disputed ? labels.disputed : fact.values.length>1 ? t('分别适用','Separate contexts') : day ? t('截至当日','As of') : t('当前结论','Current')}
              {' · '}<strong>{fact.values.join(' / ')}</strong></h3>
            <ol>{fact.events.map((e,i)=>{
              const prev = fact.events[i-1]
              const repeated = prev && prev.run_id===e.run_id && (prev.origin||prev.id)!==(e.origin||e.id)
              const basis = e.basis==='event_time' ? t('发生','Event') : e.basis==='evidence_time' ? t('原消息','Source')
                : e.basis==='created_at' ? t('未填发生时间','No event date') : t('未知','Unknown')
              const when = basis+' '+timeLabel(e.event_time)
              const recorded = t('录入','Recorded')+' '+timeLabel(e.recorded_at)
              return <li key={e.id+'-'+i} data-state={e.status}>
                <b>{e.value}</b> · {labels[e.status]} {repeated && t('再次确认','Reconfirmed')}
                <small>{axis==='event' ? when+' · '+recorded : recorded+' · '+when}</small>
                <button className="kg-link" onClick={()=>inspect(e.id)}>{e.title}</button>
                {e.origin && e.origin_message && <button className="kg-link" onClick={()=>inspect(e.origin!,e.origin_message)}>{t('原文','Source')}</button>}
                {e.quote && <details><summary>{t('证据摘录','Evidence')}</summary>{e.quote}</details>}
              </li>
            })}</ol>
            {!day && !!fact.conflicts.length && <details key={fact.id}>
              <summary>{fact.disputed ? t('核对分歧','Resolve conflict') : t('修正判断','Revise decision')}</summary>
              {fact.conflicts.map(pair=><Review key={pair.id+pair.revision} ctx={ctx} pair={pair} inspect={inspect} changed={changed}/>)}
            </details>}
          </div>
        </div>}
      {data.total>12 && <div className="kg-tools">
        <button disabled={!offset} onClick={()=>setOffset(offset-12)}>{t('上一组','Previous')}</button>
        {offset+1}–{offset+data.items.length} / {data.total}
        <button disabled={offset+12>=data.total} onClick={()=>setOffset(offset+12)}>{t('下一组','Next')}</button>
      </div>}
      {renderGraph?.(data.graph)}
    </>}
  </section>
}
