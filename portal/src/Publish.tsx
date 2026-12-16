import { useEffect, useRef, useState } from 'react'
import type { PanelProps } from './api'

type Props = Pick<PanelProps, 'request' | 't'> & {
  path: string
  denied: (error: unknown) => void
  close: (message?: string) => void
}
type Draft = { target: string; title: string; body: string }
type Preview = {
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

  async function submit() {
    const signal = active.current!.signal
    if (busy || signal.aborted) return
    setBusy(true)
    setError('')
    const data = { target: draft.target, title: draft.title.trim(), body: draft.body.trim() }
    const init = {
      method: 'POST', signal, headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(preview ? { ...data, confirmation: preview.confirmation } : data),
    }
    try {
      if (preview) {
        const result = await request<{ published: boolean; revision: number }>(path, init)
        if (signal.aborted) return
        if (!result.published || result.revision !== preview.revision + 1) throw new Error()
        close(t('已发布到', 'Published to') + ' ' + preview.group + ' · v' + result.revision)
      } else {
        const result = await request<Preview>(path, init)
        if (signal.aborted) return
        if (!result.confirmation || !result.recipients?.length || !result.group ||
            !Number.isSafeInteger(result.revision) || result.title !== data.title || result.body !== data.body) throw new Error()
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
          <h3>{preview.title}</h3><p className="mem-body">{preview.body}</p>
          <strong>{preview.group} · v{preview.revision + 1}</strong>
          <ul>{preview.recipients.map(person => <li key={person.kind + ':' + person.member}>
            {person.member} · {person.kind === 'app_agent' ? 'CoForge App' : person.kind === 'agent' ? 'Agent' : t('成员', 'Member')}
            {' · '}{person.role === 'write' ? t('读写', 'Read and write') : t('只读', 'Read only')}
          </li>)}</ul>
        </section> : <>
          <p>{t('仅发送手写结论，个人原文保留在私有空间。', 'Only the conclusion is shared. The original stays private.')}</p>
          <label>{t('目标小组', 'Group')}<select required disabled={busy} value={draft.target}
            onChange={e => setDraft({ ...draft, target: e.target.value })}>
            <option value="">{t('请选择', 'Select a group')}</option>
            {groups.map(s => <option key={s.space} value={s.space}>{s.name} · {s.space}</option>)}
          </select></label>
          <label>{t('标题', 'Title')}<input required disabled={busy} value={draft.title} maxLength={200}
            onChange={e => setDraft({ ...draft, title: e.target.value })} /></label>
          <label>{t('共享结论', 'Conclusion')}<textarea required disabled={busy} rows={4} maxLength={4000}
            value={draft.body} onChange={e => setDraft({ ...draft, body: e.target.value })} /></label>
        </>}
      <div className="mem-actions">
        <button type="button" disabled={busy} onClick={() => close()}>{t('取消', 'Cancel')}</button>
        {preview && <button type="button" disabled={busy} onClick={() => setPreview(undefined)}>{t('编辑', 'Edit')}</button>}
        {!!groups?.length && <button className="mem-primary" disabled={busy || !draft.target || !draft.title.trim() || !draft.body.trim()}>
          {busy ? t('处理中…', 'Working…') : preview ? t('确认发布', 'Confirm publication') : t('预览发布', 'Preview')}
        </button>}
      </div>
    </form>
  </dialog>
}
