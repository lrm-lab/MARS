import { useEffect, useRef, useState } from 'react'
import type { PanelProps } from './api'

type Props = Pick<PanelProps, 'request' | 't'> & {
  path: string
  denied: (error: unknown) => void
  close: (message?: string) => void
}
type Draft = { target: string; title: string; body: string }
type Publication = { version: number; title: string; body: string; state: 'current'|'historical'
  recorded_from: string; ended_by?: { action: string; reason: string } }
type History = { entry?: string; version?: number; items: Publication[] }
type Preview = {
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
  const withdraw = action === 'withdraw'
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  function failed(reason: unknown) {
    const status = (reason as { status?: number })?.status
    if (status && [401, 403, 404, 412].includes(status)) return denied(reason)
    setPreview(undefined)
    setError(status === 409
      ? t('成员或版本已变化，请重新预览并确认。', 'Audience or version changed. Preview and confirm again.')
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

  async function inspect() {
    const signal = active.current!.signal
    setBusy(true)
    setError('')
    setHistory(undefined)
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
    if (busy || signal.aborted) return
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
    const text = { title: draft.title.trim(), body: draft.body.trim(),
      ...(instant && {event_time:instant.toISOString()}) }
    const data = { target: draft.target, ...(!withdraw && text), ...(action && {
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
        setPreview(result)
      }
    } catch (reason) {
      if (!signal.aborted) failed(reason)
    } finally {
      if (!signal.aborted) setBusy(false)
    }
  }

  return <dialog className="mem-dialog" ref={dialog} aria-labelledby="mem-title"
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
            ? new Date(preview.event_time).toLocaleString(undefined,{timeZoneName:'shortOffset'})+' · '+zone
            : t('未确认，本版不保留之前的时间','Unconfirmed. This version clears any previous time.')}</p>}
          {action && <p>{reason}</p>}
          <strong>{preview.group} · v{preview.revision + 1}</strong>
          <ul>{preview.recipients.map(person => <li key={person.kind + ':' + person.member}>
            {person.member} · {person.kind === 'app_agent' ? 'CoForge App' : person.kind === 'agent' ? 'Agent' : t('成员', 'Member')}
            {' · '}{person.role === 'write' ? t('读写', 'Read and write') : t('只读', 'Read only')}
          </li>)}</ul>
        </section> : <>
          <p>{t('个人原文保留在私有空间。', 'The original stays private.')}</p>
          <label>{t('目标小组', 'Group')}<select required disabled={busy} value={draft.target}
            onChange={e => {
              setDraft({ ...draft, target: e.target.value })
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
              <p className="mem-body">{v.body}</p><small>{v.recorded_from} {v.ended_by?.reason}</small>
            </details>)}
            {history.items[0]?.state==='current' && <div className="mem-actions">
              <button type="button" disabled={busy} onClick={() => {
                setAction('correct'); setEventTime('')
                setDraft({target:draft.target,title:history.items[0].title,body:history.items[0].body})
              }}>{t('更正当前版','Correct current')}</button>
              <button type="button" disabled={busy} onClick={() => setAction('withdraw')}>{t('撤回当前版','Withdraw current')}</button>
            </div>}
          </section>}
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
        </>}
      <div className="mem-actions">
        <button type="button" disabled={busy} onClick={() => close()}>{t('取消', 'Cancel')}</button>
        {preview && <button type="button" disabled={busy} onClick={() => setPreview(undefined)}>{t('编辑', 'Edit')}</button>}
        {!!groups?.length && <button className="mem-primary" disabled={busy || !draft.target || (!!action && !reason.trim()) || (!withdraw && (!draft.title.trim() || !draft.body.trim()))}>
          {busy ? t('处理中…', 'Working…') : withdraw ? (preview ? t('确认撤回','Confirm withdrawal') : t('预览撤回','Preview withdrawal')) : preview ? t('确认发布', 'Confirm publication') : t('预览发布', 'Preview')}
        </button>}
      </div>
    </form>
  </dialog>
}
