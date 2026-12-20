import {useEffect, useRef, useState} from 'react'
import {ApiError, type PanelProps} from './api'

type Props = Pick<PanelProps,'request'|'t'> & {
  path:string; head:number; saved:()=>void; denied:(error:unknown)=>void
}
type Version = {title:string;body:string;version:number;recorded_from:string}
type Purpose = 'owner'|'coforge-dm'|'product'|'development'
type Comparison = {purpose:Purpose;previous:Version; current:Version; confirmation:string}
type Decision = 'newer_current'|'older_current'|'separate_contexts'|'open'
type Side = {value:string;title:string;id:string}
type Conflict = {id:string;revision:string;resolution:Decision;older:Side;newer:Side}
type Event = Side & {recorded_at:string;event_time:string;status:'current'|'historical'|'disputed';quote:string}
type Fact = {id:string;entity:string;property:string;scope:string;events:Event[];conflicts:Conflict[];disputed:boolean}
type Timeline = {purpose:Purpose;selected?:Version;items:Fact[];total:number}
type Choice = {conflict:string;resolution:Decision;revision:string}
type Preview = {values:string[];disputed:boolean;confirmation:string}

function endOfDay(date:string) {
  if (!date) return ''
  const d=new Date(date+'T23:59:59.999')
  return d.toISOString().replace('.999Z','.999999Z')
}

export default function OwnerHistory(props:Props) {
  const [open,setOpen]=useState(false)
  return <>
    <button onClick={()=>setOpen(true)}>{props.t('版本与事实演进','Versions and facts')}</button>
    {open && <Review {...props} close={()=>setOpen(false)}/>}
  </>
}

function Review({path,head,t,request,denied,saved,close}:Props & {close:()=>void}) {
  const ref=useRef<HTMLDialogElement>(null)
  const [view,setView]=useState(head>1?'versions':'facts')
  const [version,setVersion]=useState(head-1)
  const [comparison,setComparison]=useState<Comparison>()
  const [confirm,setConfirm]=useState(false)
  const [axis,setAxis]=useState('recorded')
  const [date,setDate]=useState('')
  const [offset,setOffset]=useState(0)
  const [page,setPage]=useState<Timeline>()
  const [preview,setPreview]=useState<(Preview & Choice)>()
  const [busy,setBusy]=useState(false)
  const [refresh,setRefresh]=useState(0)
  const [error,setError]=useState('')
  const send=<T,>(data:object,signal?:AbortSignal)=>request<T>(path+'?review',{
    method:'POST',signal,body:JSON.stringify({...data,head})})
  const purpose = view==='versions'?comparison?.purpose:page?.purpose
  const purposes = {
    owner:t('本人记录','Owner notes'), 'coforge-dm':t('个人私信','Personal DM'),
    product:t('产品 Agent','Product Agent'), development:t('开发 Agent','Development Agent'),
  }
  const labels = {
    newer_current:t('采用较新判断','Use newer'), older_current:t('采用较早判断','Use earlier'),
    separate_contexts:t('分别适用','Separate contexts'), open:t('撤销裁决','Undo decision')
  }
  function fail(e:unknown) {
    if (e instanceof ApiError && e.status===400) {
      setError(t('请检查日期和版本。','Check the date and version.'))
    } else denied(e)
  }
  useEffect(()=>{
    const modal=ref.current!
    modal.showModal()
    return ()=>modal.close()
  },[])
  useEffect(()=>{
    const controller=new AbortController()
    setPreview(undefined); setConfirm(false); setComparison(undefined); setPage(undefined); setError('')
    setBusy(true)
    async function load() {
      if (view==='versions') {
        const data=await send<Comparison>({action:'compare',version},controller.signal)
        if (!controller.signal.aborted) setComparison(data)
      } else {
        const data=await send<Timeline>({action:'timeline',axis,until:endOfDay(date),offset},controller.signal)
        if (!controller.signal.aborted) setPage(data)
      }
    }
    load().catch(e=>{if(!controller.signal.aborted) fail(e)})
      .finally(()=>{if(!controller.signal.aborted) setBusy(false)})
    return ()=>controller.abort()
  },[axis,date,offset,version,view,refresh,path,head])
  async function act(work:()=>Promise<void>) {
    if (busy) return
    setBusy(true); setError('')
    try { await work() } catch(e) { fail(e) } finally { setBusy(false) }
  }
  function restore() {
    if (!comparison || comparison.previous.version!==version) return
    void act(async()=>{
      await send({action:'restore',version,confirmation:comparison.confirmation})
      saved()
    })
  }
  function decide(pair:Conflict,resolution:Decision) {
    const choice={conflict:pair.id,revision:pair.revision,resolution}
    void act(async()=>{
      const result=await send<Preview>({action:'preview',...choice})
      setPreview({...result,...choice})
    })
  }
  function resolve() {
    if (!preview) return
    const {conflict,revision,resolution,confirmation}=preview
    void act(async()=>{
      await send({action:'resolve',conflict,revision,resolution,confirmation})
      setPreview(undefined); setRefresh(v=>v+1)
    })
  }
  const format=(iso:string)=>new Date(iso).toLocaleString()
  const card=(row:Version,title:string)=><section className="history-card">
    <small>{title} · v{row.version} · {format(row.recorded_from)}</small>
    <h4>{row.title}</h4><div tabIndex={0}>{row.body}</div>
  </section>
  return <dialog ref={ref} className="mem-dialog history" aria-labelledby="history-title"
    onCancel={e=>{e.preventDefault();if(!busy) close()}}>
    <div className="mem-meta"><h2 id="history-title">{t('个人记忆','Private memory')} · v{head}</h2>
      <button disabled={busy} onClick={close}>{t('关闭','Close')}</button></div>
    <div className="mem-meta">
      {head>1 && <button disabled={busy} aria-pressed={view==='versions'} onClick={()=>setView('versions')}>{t('逐版比较','Compare versions')}</button>}
      <button disabled={busy} aria-pressed={view==='facts'} onClick={()=>setView('facts')}>{t('事实演进','Fact timeline')}</button>
    </div>
    {purpose && <p className="history-purpose">{t('适用范围','Scope')} · <b>{purposes[purpose]}</b>
      {t('，仅比较同一来源的事实。',' · Only facts from this source are compared.')}</p>}
    {error && <p role="alert">{error}</p>}
    {busy && <p role="status">{t('正在核对…','Checking…')}</p>}
    {view==='versions' ? <>
      <div className="mem-meta">
        <button disabled={busy||version<=1} onClick={()=>setVersion(version-1)}>{t('更早一版','Earlier')}</button>
        <span>v{version} / v{head}</span>
        <button disabled={busy||version>=head-1} onClick={()=>setVersion(version+1)}>{t('更晚一版','Later')}</button>
      </div>
      {comparison && <><div className="history-compare">
        {card(comparison.previous,t('所选版本','Selected'))}{card(comparison.current,t('当前版本','Current'))}
      </div>
      {!confirm ? <button disabled={busy} onClick={()=>setConfirm(true)}>{t('恢复所选内容','Restore selected content')}</button> : <>
        <p>{t('将标题和正文保存为新版本，保留现有历史，已发布副本不变。','Save this title and body as a new version. History and published copies stay unchanged.')}</p>
        <div className="mem-actions"><button disabled={busy} onClick={()=>setConfirm(false)}>{t('取消','Cancel')}</button>
          <button disabled={busy} className="mem-primary" onClick={restore}>{t('确认恢复为','Confirm as')} v{head+1}</button></div>
      </>}</>}
    </> : <>
      <div className="mem-meta">
        <label>{t('时间依据','Time basis')}<select value={axis} disabled={busy} onChange={e=>{setAxis(e.target.value);setOffset(0)}}>
          <option value="recorded">{t('录入时间','Recorded time')}</option><option value="event">{t('发生时间','Event time')}</option>
        </select></label>
        <label>{t('截至当地日期末','Through local date')}<input type="date" value={date} disabled={busy}
          onChange={e=>{setDate(e.target.value);setOffset(0)}}/></label>
        {date && <button disabled={busy} onClick={()=>{setDate('');setOffset(0)}}>{t('回到当前','Back to current')}</button>}
      </div>
      <p>{axis==='recorded'?t('按当时录入的版本回看，排除已撤回记录。','Recorded versions exclude withdrawn notes.'):
        t('只筛当前版本。未指定发生时间时使用该版本录入时间。','Filters current versions by event time, falling back to version time.')}</p>
      {page?.selected && card(page.selected,t('当时版本','As recorded'))}
      {page?.total===0 && <p>{t('此范围没有可展示的事实。','No facts in this range.')}</p>}
      {page?.items.map(fact=><section key={fact.id}>
        <h3>{[fact.entity,fact.property,fact.scope].filter(Boolean).join(' · ')} {fact.disputed && <strong>{t('有分歧','Disputed')}</strong>}</h3>
        {fact.events.map((event,i)=><article key={i} className="history-event">
          <b>{event.value}</b> · {event.status==='historical'?t('历史','Historical'):event.status==='disputed'?t('待核对','Disputed'):t('有效','Current')}
          <small>{format(axis==='event'?event.event_time:event.recorded_at)} · {event.title} · {event.id.slice(0,8)}</small>
          {event.quote && <span>{event.quote}</span>}
        </article>)}
        {fact.conflicts.map(pair=><div className="history-pair" key={pair.id}>
          <b>{pair.older.value} → {pair.newer.value}</b>
          <p>{pair.resolution==='open'?t('请核对两个来源。','Check both sources.'):labels[pair.resolution]}</p>
          {preview?.conflict===pair.id ? <>
            <p>{labels[preview.resolution]} · {t('预览','Preview')} · {preview.values.join(' / ')} {preview.disputed?t('仍有分歧','Still disputed'):''}</p>
            <div className="mem-actions">
              <button disabled={busy} onClick={()=>setPreview(undefined)}>{t('取消','Cancel')}</button>
              <button disabled={busy} className="mem-primary" onClick={resolve}>{t('确认判断','Confirm decision')}</button>
            </div>
          </> : <div className="mem-meta">{(Object.keys(labels) as Decision[]).filter(k=>k!==pair.resolution)
            .map(k=><button disabled={busy} onClick={()=>decide(pair,k)} key={k}>{labels[k]}</button>)}</div>}
        </div>)}
      </section>)}
      {page && page.total>12 && <div className="mem-actions">
        <button disabled={busy||!offset} onClick={()=>setOffset(offset-12)}>{t('上一页','Previous')}</button>
        <span>{offset+1}–{offset+page.items.length} / {page.total}</span>
        <button disabled={busy||offset+12>=page.total} onClick={()=>setOffset(offset+12)}>{t('下一页','Next')}</button>
      </div>}
    </>}
  </dialog>
}
