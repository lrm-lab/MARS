import {ReferenceEditor,type Ref,type Declaration} from './ReferenceEditor'
import {localInstant} from './localInstant'
import { useEffect, useRef, useState } from 'react'
import type { PanelProps } from './api'

type Props = Pick<PanelProps, 'request' | 't'> & {
  path: string
  denied: (error: unknown) => void
  close: (message?: string) => void
}
type Draft = { target: string; title: string; body: string }
type Publication = Declaration & { reason?:string; version: number; title: string; body: string; state: 'current'|'historical'
  recorded_from: string; ended_by?: { action: string; reason: string } }
type History = { entry?: string; version?: number; items: Publication[] }
type Preview = Declaration & {
  needs_review?:boolean
  review_depth?:number
  review_entries?:string[]
  event_time?: string
  confirmation: string
  group: string
  title: string
  body: string
  revision: number
  recipients: { member: string; role: string; kind: string }[]
}

export default function Publish({ path, request, t, denied, close }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const active = useRef<AbortController | null>(null)
  const [groups, setGroups] = useState<PanelProps['space'][]>()
  const [draft, setDraft] = useState<Draft>({ target: '', title: '', body: '' })
  const [preview, setPreview] = useState<Preview>()
  const [history, setHistory] = useState<History>()
  const [action, setAction] = useState<'correct'|'withdraw'>()
  const [eventTime, setEventTime] = useState('')
  const graph = groups?.some(group => group.space===draft.target && group.graph)
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone
  const [reason, setReason] = useState('')
  const [refs,select]=useState<Ref[]>()
  const [kind,mark]=useState<Declaration['change_kind']>()
  const [effective,when]=useState('')
  const withdraw = action === 'withdraw'
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  function failed(reason: unknown) {
    const status = (reason as { status?: number })?.status
    if (status && [401, 403, 404, 412].includes(status)) return denied(reason)
    setPreview(undefined)
    setError(status === 409
      ? t('成员或版本已变化，请重新预览并确认。', 'Audience or version changed. Preview and confirm again.')
      : status===400 ? t('请检查依据是否重复、循环或缺失，并核对变更字段。','Check for duplicate, circular or missing references and verify change details.')
      : t('无法确认结果，请重新预览并核对。', 'Result unknown. Preview again to verify.'))
  }

  useEffect(() => {
    const node = dialog.current!
    node.showModal()
    const controller = new AbortController()
    active.current = controller
    request<{ items: PanelProps['space'][] }>('/coforge/personal-spaces', { signal: controller.signal })
      .then(result => {
        if (!controller.signal.aborted) setGroups(result.items.filter(s => s.kind === 'shared' && s.role === 'write'))
      }).catch(reason => { if (!controller.signal.aborted) failed(reason) })
    return () => { controller.abort(); node.close() }
  }, [request])

  // The private space can remain authorized after losing group rights.
  useEffect(()=>{
    if (!draft.target) return
    const ctrl=new AbortController()
    async function recheck() {
      if(document.hidden)return
      try {
        const result=await request<{items:PanelProps['space'][]}>('/coforge/personal-spaces',
          {signal:AbortSignal.any([ctrl.signal,AbortSignal.timeout(10000)])})
        if (!ctrl.signal.aborted && !result.items.some(s=>s.space===draft.target && s.kind==='shared' &&
            s.role==='write' && !!s.graph===!!graph)) denied({status:403})
      } catch(e) {if(!ctrl.signal.aborted)denied(e)}
    }
    const interval=setInterval(recheck,30000)
    window.addEventListener('focus',recheck)
    return ()=>{ctrl.abort();clearInterval(interval);window.removeEventListener('focus',recheck)}
  },[draft.target,request,graph,denied])

  async function inspect() {
    const signal = active.current!.signal
    setBusy(true)
    setError('')
    setHistory(undefined)
    if (action) {setDraft({...draft,title:'',body:''});select(undefined);setReason('');when('');setEventTime('')}
    setAction(undefined)
    try {
      const result = await request<History>(path, {
        method: 'POST', signal, headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ target: draft.target, history: true }),
      })
      if (!signal.aborted) setHistory(result)
    } catch (e) { if (!signal.aborted) failed(e) }
    finally { if (!signal.aborted) setBusy(false) }
  }

  async function submit() {
    const signal = active.current!.signal
    if (busy || signal.aborted || (action==='correct' && !kind)) return
    setBusy(true)
    setError('')
    const instant = graph && !withdraw && eventTime ? new Date(eventTime) : undefined
    // Reject a missing wall-clock time in a daylight-saving gap.
    if (instant && (!Number.isFinite(+instant) || instant.getHours()!==Number(eventTime.slice(11,13))
        || instant.getDate()!==Number(eventTime.slice(8,10)) || instant.getMinutes()!==Number(eventTime.slice(14,16)))) {
      setBusy(false)
      setError(t('请核对本地日期、时间和时区。','Check the local date, time and time zone.'))
      return
    }
    const start=action==='correct' && effective ? new Date(effective) : undefined
    if (start && (!Number.isFinite(+start) || start.getDate()!==Number(effective.slice(8,10)) ||
        start.getHours()!==Number(effective.slice(11,13)) || start.getMinutes()!==Number(effective.slice(14,16)))) {
      setBusy(false);setError(t('请核对生效时间和时区。','Check the effective time and time zone.'));return
    }
    const declaration:Declaration={
      ...(!withdraw && refs && {references:refs}),
      ...(action==='correct' && {change_kind:kind,...(start && {effective_at:start.toISOString()})})
    }
    const text = { title: draft.title.trim(), body: draft.body.trim(),
      ...(instant && {event_time:instant.toISOString()}) }
    const data = { ...declaration, target: draft.target, ...(!withdraw && text), ...(action && {
      action, entry: history?.entry, expected_version: history?.version, reason: reason.trim(),
    }) }
    const init = {
      method: 'POST', signal, headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(preview ? { ...data, confirmation: preview.confirmation } : data),
    }
    try {
      if (preview) {
        const result = await request<{ published: boolean; withdrawn?: boolean; revision: number }>(path, init)
        if (signal.aborted) return
        if (!(withdraw ? result.withdrawn : result.published) || result.revision !== preview.revision + 1) throw new Error()
        close((withdraw ? t('已撤回', 'Withdrawn from') : t('已发布到', 'Published to')) + ' ' + preview.group + ' · v' + result.revision)
      } else {
        const result = await request<Preview>(path, init)
        if (signal.aborted) return
        if (!result.confirmation || !result.recipients?.length || !result.group ||
            !Number.isSafeInteger(result.revision) || result.title !== (withdraw ? '' : text.title) || result.body !== (withdraw ? '' : text.body)) throw new Error()
        if (instant ? !result.event_time || Date.parse(result.event_time)!==+instant : result.event_time) throw new Error()
        const received=result.references
        if (result.change_kind!==declaration.change_kind ||
            (start ? Date.parse(result.effective_at??'')!==+start : !!result.effective_at) ||
            (declaration.references ? (!received || received.length!==declaration.references.length ||
              declaration.references.some((ref,i)=>ref.entry!==received[i].entry || ref.revision!==received[i].revision))
              : !!received?.length)) throw new Error()
        if (received?.length) {
          const affected=result.review_entries
          if (!Array.isArray(affected) || affected.some(id=>!received.some(r=>r.entry===id)) ||
              new Set(affected).size!==affected.length || result.needs_review!==(affected.length>0) ||
              !Number.isSafeInteger(result.review_depth) ||
              (affected.length ? result.review_depth!<2 : result.review_depth!==0)) throw new Error()
        }
        setPreview(result)
      }
    } catch (reason) {
      if (!signal.aborted) failed(reason)
    } finally {
      if (!signal.aborted) setBusy(false)
    }
  }

  return <dialog className="mem-dialog publication" ref={dialog} aria-labelledby="mem-title"
    onCancel={event => { event.preventDefault(); if (!busy) close() }}>
    <h2 id="mem-title">{preview ? t('核对结论和受众', 'Review conclusion and audience') : t('向小组发布结论', 'Publish a conclusion')}</h2>
    <form onSubmit={event => { event.preventDefault(); void submit() }}>
      {error && <p role="alert">{error}</p>}
      {!groups ? !error && <p role="status">{t('正在加载…', 'Loading…')}</p>
        : groups.length === 0 ? <p>{t('暂无可写入的小组。', 'No writable groups.')}</p>
        : preview ? <section>
          {withdraw ? <h3>{t('撤回当前结论，历史版本不会重新生效。','Withdraw this conclusion without restoring earlier versions.')}</h3>
            : <><h3>{preview.title}</h3><p className="mem-body">{preview.body}</p></>}
          {graph && !withdraw && <p>{t('发生时间','Event time')} · {preview.event_time
            ? localInstant(preview.event_time,t)+' · '+zone
            : t('未确认，本版不保留之前的时间','Unconfirmed. This version clears any previous time.')}</p>}
          {preview.change_kind && <p>{preview.change_kind==='correction'?t('当时记录有误','Correction'):t('后来发生变化','Later change')}
            {' · '}{preview.effective_at?t('生效','Effective')+' '+localInstant(preview.effective_at,t):t('生效时间未确认','Effective time unconfirmed')}</p>}
          {preview.references && <p>{t('同组依据','Group sources')} · {preview.references.length}</p>}
          {preview.needs_review && <div role="status" className="pub-alert">
            <strong>{t('间接依据待复核','Check indirect evidence')} · {preview.review_depth} {t('层','hops')}</strong>
            <p>{t('所选版本仍在，但它依赖的依据已变化。请先核实，再决定是否发布。','A selected publication is still current, but its sources have changed. Verify before publishing.')}</p>
          </div>}
          {preview.references?.map(r=><p key={r.entry}>{r.entry} · v{r.revision}
            {preview.review_entries?.includes(r.entry) && <strong> · {t('依据待核','Review needed')}</strong>}</p>)}
          {action && <p>{t('原因仅发布人可见','Reason visible only to the publisher')} · {reason}</p>}
          <strong>{preview.group} · v{preview.revision + 1}</strong>
          <ul>{preview.recipients.map(person => <li key={person.kind + ':' + person.member}>
            {person.member} · {person.kind === 'app_agent' ? 'CoForge App' : person.kind === 'agent' ? 'Agent' : t('成员', 'Member')}
            {' · '}{person.role === 'write' ? t('读写', 'Read and write') : t('只读', 'Read only')}
          </li>)}</ul>
        </section> : <>
          <p>{t('个人原文保留在私有空间。', 'The original stays private.')}</p>
          <label>{t('目标小组', 'Group')}<select required disabled={busy} value={draft.target}
            onChange={e => {
              setDraft({title:'',body:'',target:e.target.value})
              select(undefined);when('');mark(undefined);setError('')
              setAction(undefined); setHistory(undefined); setReason(''); setEventTime('')
            }}>
            <option value="">{t('请选择', 'Select a group')}</option>
            {groups.map(s => <option key={s.space} value={s.space}>{s.name} · {s.space}</option>)}
          </select></label>
          {draft.target && <button type="button" disabled={busy} onClick={() => void inspect()}>
            {t('查看发布历史与撤回', 'Review publication history or withdraw')}</button>}
          {history && <section>
            {!history.items.length && <p>{t('尚无发布记录。','No publications yet.')}</p>}
            {history.items.map(v => <details key={v.version}>
              <summary>v{v.version} · {v.state==='current' ? t('当前','Current') : t('历史','Historical')} · {v.title}</summary>
              <p className="mem-body">{v.body}</p><small>{t('记录于','Recorded')} {v.recorded_from} {v.reason}</small>
              {v.change_kind && <p>{v.change_kind==='correction'?t('当时记录有误','Correction'):t('后来发生变化','Later change')}
                {v.effective_at && ' · '+t('生效','Effective')+' '+localInstant(v.effective_at,t)}</p>}
              {v.ended_by && <p>{t('结束原因','Ended because')} · {v.ended_by.reason}</p>}
              {v.references?.map(r=><p key={r.entry}>{r.entry} · v{r.revision}</p>)}
            </details>)}
            {history.items[0]?.state==='current' && <div className="mem-actions">
              <button type="button" disabled={busy} onClick={() => {
                setAction('correct');setEventTime('');when('');mark(undefined);setReason('')
                select(history.items[0].references?.map(({entry,revision})=>({entry,revision})))
                setDraft({target:draft.target,title:history.items[0].title,body:history.items[0].body})
              }}>{t('更正当前版','Correct current')}</button>
              <button type="button" disabled={busy} onClick={() => {setAction('withdraw');setReason('');select(undefined)}}>{t('撤回当前版','Withdraw current')}</button>
            </div>}
          </section>}
          {action==='correct' && <>
            <label>{t('变更类型','Type of change')}
              <select required value={kind??''} disabled={busy} onChange={e=>mark(e.target.value as typeof kind)}>
                <option value="" disabled>{t('请选择变更类型','Choose a change type')}</option>
                <option value="correction">{t('当时记录有误','Correct a recording error')}</option>
                <option value="update">{t('后来发生变化','Record a later change')}</option>
              </select></label>
            <label>{t('生效时间（可选）','Effective from (optional)')} · {zone}
              <input type="datetime-local" value={effective} disabled={busy} onChange={e=>when(e.target.value)}/></label>
            <small>{t('请逐条核对原依据，失效的版本需移除或重选。','Review the original sources. Remove or replace obsolete versions.')}</small>
          </>}
          {action && <label>{t('变更原因（不要填写私密原文）','Reason (omit private text)')}
            <input required disabled={busy} value={reason} maxLength={500} onChange={e => setReason(e.target.value)} /></label>}
          {graph && !withdraw && <>
            <label>{t('发生时间（可选）','Event time (optional)')} · {zone}
              <input type="datetime-local" value={eventTime} disabled={busy} onChange={e=>setEventTime(e.target.value)}/>
            </label>
            <small>{t('仅填写可共享的时间。留空表示本版未确认，不沿用上版时间。',
              'Share only a time the group may see. Leave blank for unconfirmed, even on updates.')}</small>
          </>}
          {!withdraw && <><label>{t('标题', 'Title')}<input required disabled={busy} value={draft.title} maxLength={200}
            onChange={e => setDraft({ ...draft, title: e.target.value })} /></label>
          <label>{t('共享结论', 'Conclusion')}<textarea required disabled={busy} rows={4} maxLength={4000}
            value={draft.body} onChange={e => setDraft({ ...draft, body: e.target.value })} /></label></>}
          {draft.target && !withdraw && <ReferenceEditor key={draft.target+action} target={draft.target}
            self={history?.entry} busy={busy} refs={refs??[]} update={select} request={request} t={t} denied={denied}/>}
        </>}
      <div className="mem-actions">
        <button type="button" disabled={busy} onClick={() => close()}>{t('取消', 'Cancel')}</button>
        {preview && <button type="button" disabled={busy} onClick={() => setPreview(undefined)}>{t('编辑', 'Edit')}</button>}
        {!!groups?.length && <button className="mem-primary" disabled={busy || !draft.target || (action==='correct' && !kind) || (!!action && !reason.trim()) || (!withdraw && (!draft.title.trim() || !draft.body.trim()))}>
          {busy ? t('处理中…', 'Working…') : withdraw ? (preview ? t('确认撤回','Confirm withdrawal') : t('预览撤回','Preview withdrawal')) : preview ? t('确认发布', 'Confirm publication') : t('预览发布', 'Preview')}
        </button>}
      </div>
    </form>
  </dialog>
}
