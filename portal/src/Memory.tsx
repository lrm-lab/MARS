import {NoteAccess} from "./NoteAccess"
import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, ChevronLeft, ChevronRight, FileText, LockKeyhole, RefreshCw, Search, Send, Users } from 'lucide-react'
import { spacesPath as root, type PanelProps } from './api'
import {CreateNote} from './CreateNote'
import Publish from './Publish'
import OwnerHistory from './OwnerHistory'
import './memory.css'

const limit = 10

type Entry = {
  id: string
  space: string
  title: string
  excerpt?: string
  body?: string
  source?: string
  origin?: string
  origin_message?: string
  version?: number
  revision?: number
  updated_at?: string
  provenance?: { space: string; entry: string; revision: number }
}
type Page = { items: Entry[]; next_offset: number | null; mode?: string; fallback?: string }

function published(item: Entry, space: string) {
  const p = item.provenance
  return item.space === space && p?.space === space && p.entry === item.id &&
    Number.isSafeInteger(p.revision) && p.revision > 0
}

function status(error: unknown) {
  return (error as { status?: number })?.status
}

export default function Memory(props: PanelProps) {
  const { user, space } = props
  return <Results key={JSON.stringify([user.workspace_id, user.sub, space.space, space.role])} {...props} />
}

function Results({ space, request, t }: PanelProps) {
  const shared = space.kind === 'shared'
  const path = root + '/' + encodeURIComponent(space.space) + '/entries'
  const [input, setInput] = useState('')
  const [titlesOnly, setTitlesOnly] = useState(false)
  const [filter, setFilter] = useState({ q: '', offset: 0 })
  const [page, setPage] = useState<Page>()
  const [selection, setSelection] = useState<Entry>()
  const [detail, setDetail] = useState<Entry>()
  const [error, setError] = useState<'access' | 'changed' | 'network'>()
  const [editing,setEditing] = useState(false)
  const [creating,setCreating] = useState(false)
  const [publishing, setPublishing] = useState(false)
  const [notice, setNotice] = useState('')
  const heading = useRef<HTMLHeadingElement>(null)
  const trigger = useRef<HTMLButtonElement | null>(null)
  const pending = useRef<AbortController | null>(null)
  const params = new URLSearchParams({ q: filter.q, limit: String(limit), offset: String(filter.offset) })
  const url = path + (shared ? '?published=1&' : '?') + params

  function clear() {
    pending.current?.abort()
    setSelection(undefined)
    setDetail(undefined)
    setPublishing(false)
    setCreating(false)
    setEditing(false)
    setNotice('')
  }

  function fail(reason: unknown) {
    clear()
    setPage(undefined)
    const code = status(reason)
    if (code && [401, 403, 404, 412].includes(code)) {
      setInput('')
      setFilter({ q: '', offset: 0 })
      setError('access')
    } else {
      setError(code === 409 ? 'changed' : 'network')
    }
  }

  function search(q: string, offset = 0) {
    clear()
    setPage(undefined)
    setError(undefined)
    setFilter({ q: q.trim(), offset })
  }

  // Only one list or detail read may commit. Aborting also covers transports
  // that finish after a switch, a denied request, or a more recent search.
  useEffect(() => {
    if (error) return
    const controller = new AbortController()
    pending.current = controller
    const init = { signal: controller.signal, cache: 'no-store' as const }
    async function read() {
      if (selection && !shared) {
        const entry = await request<Entry>(path + '/' + encodeURIComponent(selection.id), init)
        if (controller.signal.aborted) return
        if (entry.space !== space.space || entry.id !== selection.id) return fail({ status: 409 })
        setDetail(entry)
        return
      }

      // Ordinary group detail is mutable and has no publication provenance.
      // Read the published page again. Never substitute an unversioned body.
      const result = await request<Page>(url, init)
      if (controller.signal.aborted) return
      if (result.items.some(row => row.space !== space.space || (shared && !published(row, space.space)))) {
        return fail({ status: 409 })
      }
      if (selection) {
        const current = result.items.find(row => row.id === selection.id)
        if (!current || current.provenance?.revision !== selection.provenance?.revision) {
          return fail({ status: 409 })
        }
        setDetail(current)
      }
      setPage(result)
    }
    read().catch(reason => { if (!controller.signal.aborted) fail(reason) })
    return () => controller.abort()
  }, [request, filter, selection, error, path, shared, space.space, url])

  useEffect(() => {
    if (error) return
    const controller = new AbortController()
    let checking = false
    async function check() {
      if (checking || document.hidden) return
      checking = true
      try {
        const result = await request<{ items: PanelProps['space'][] }>(root, {
          signal: controller.signal, cache: 'no-store',
        })
        if (!controller.signal.aborted && !result.items.some(s => s.space === space.space && s.role === space.role && s.owner === space.owner && s.kind === space.kind && (!space.personal_clients || s.personal_clients))) {
          fail({ status: 403 })
        }
      } catch (reason) {
        if (!controller.signal.aborted) fail(reason)
      } finally {
        checking = false
      }
    }
    const timer = window.setInterval(check, 30000)
    window.addEventListener('focus', check)
    return () => {
      controller.abort()
      window.clearInterval(timer)
      window.removeEventListener('focus', check)
    }
  }, [request, space.space, space.role, space.owner, space.kind, space.personal_clients, error])

  useEffect(() => {
    if (selection) heading.current?.focus()
  }, [selection])

  const visible = page?.items.filter(item => !titlesOnly || item.title.toLowerCase().includes(filter.q.toLowerCase()))
  const label = shared ? t('已发布', 'Published') : space.note_access ? t('个人空间', 'Personal space') : t('仅自己', 'Private')
  const hint = t('在当前空间搜索', 'Search this space')
  const retry = <button type="button" onClick={() => search(filter.q)}>
    <RefreshCw size={16} />{t('重新查询', 'Search again')}
  </button>
  const agentSource=detail?.source?.startsWith('dm-product-') ? t('产品 Agent','Product Agent')
    : detail?.source?.startsWith('dm-development-') ? t('开发 Agent','Development Agent') : undefined
  const revision = detail?.provenance?.revision ?? detail?.version ?? detail?.revision
  return <section className={'mem-panel' + (selection ? ' mem-open' : '')}>
    <form className="mem-tools" role="search" onSubmit={event => { event.preventDefault(); search(input) }}>
      <label><Search size={18} /><input type="search" value={input} maxLength={400} aria-label={hint}
        placeholder={hint} onChange={event => setInput(event.target.value)} /></label>
      <button className="mem-primary">{t('搜索', 'Search')}</button>
    </form>
    {!error && page && space.kind==='user' && space.owner && space.role==='write' && <>
      <button type="button" onClick={()=>setCreating(true)}>{t('新建个人记忆','New private memory')}</button>
      {creating && <CreateNote path={path} t={t} request={request} space={space} denied={fail}
        close={()=>setCreating(false)} saved={()=>{setInput('');setTitlesOnly(false);search('')}}/>}
    </>}
    {error ? <div className="mem-message" role="alert">
      <p>{error === 'access' ? t('空间不可用或访问权限已变化。', 'Space unavailable or access changed.')
        : error === 'changed' ? t('当前版本不可用，请重新查询。', 'This version is unavailable. Search again.')
        : t('加载失败，请稍后重试。', 'Unable to load. Please try again.')}</p>{retry}
    </div> : <div className="mem-split">
      <section className="mem-list" aria-label={t('记忆列表', 'Results')}>
        <div className="mem-meta" role="status">
          {shared ? <Users size={16} /> : <LockKeyhole size={16} />}{label}
          {page && page.items.length > 0 && <span>{filter.offset + 1}–{filter.offset + page.items.length}</span>}
          {page?.mode && <span>{page.mode}</span>}
          {filter.q && <button aria-pressed={titlesOnly} onClick={() => { clear(); setTitlesOnly(!titlesOnly) }}>
            {t('本页仅标题匹配', 'Title matches on this page')}
          </button>}
        </div>
        {!page ? <p role="status">{t('正在加载…', 'Loading…')}</p>
          : !page.items.length ? <p role="status">{filter.q ? t('未找到相关记忆', 'No matches')
            : shared ? t('本组还没有已发布记忆', 'No publications yet') : t('还没有个人记忆', 'No private memories yet')}</p>
          : !visible?.length ? <p role="status">{t('本页没有匹配的标题', 'No matching titles on this page')}</p>
          : <ul>{visible.map(row => <li key={row.id}>
            <button aria-current={selection?.id === row.id} onClick={event => {
              trigger.current = event.currentTarget
              clear()
              setSelection({ ...row })
            }}>
              <strong>{row.title}</strong>
              <span>{row.excerpt}</span>
              {row.provenance && <small>v{row.provenance.revision}</small>}
            </button>
          </li>)}</ul>}
        {page && (filter.offset > 0 || page.next_offset != null) && <div className="mem-actions">
          <button disabled={!filter.offset} onClick={() => search(filter.q, Math.max(0, filter.offset - limit))}>
            <ChevronLeft size={16} />{t('上一页', 'Previous')}</button>
          <button disabled={page.next_offset == null} onClick={() => search(filter.q, page.next_offset!)}>
            {t('下一页', 'Next')}<ChevronRight size={16} /></button>
        </div>}
      </section>
      <section className="mem-detail" aria-label={t('记忆详情', 'Details')}>
        {!selection ? <div className="mem-message"><FileText size={28} />{t('选择一条记忆查看出处', 'Select a memory to inspect its source')}</div>
          : <>
            <button className="mem-back" onClick={() => {
              clear()
              requestAnimationFrame(() => trigger.current?.focus())
            }}><ArrowLeft size={16} />{t('返回列表', 'Back to results')}</button>
            <h2 ref={heading} tabIndex={-1}>{detail?.title ?? t('正在核对版本…', 'Checking version…')}</h2>
            {detail && <>
              <div className="mem-meta"><b>{label}</b>{revision != null && <span>v{revision}</span>}</div>
              <p className="mem-body">{detail.body ?? detail.excerpt}</p>
              {shared && detail.body == null && <div className="mem-warning">
                {t('以上为发布摘录，当前版本全文不可用。', 'Published excerpt only. Full text unavailable for this version.')}{retry}
              </div>}
              <h3>{t('来源与版本', 'Source and version')}</h3>
              <dl>
                <dt>{t('范围', 'Scope')}</dt><dd>{space.name} · {shared ? t('获授权的小组读者', 'Authorized readers') : label}</dd>
                <dt>{t('出处', 'Source')}</dt><dd>{shared ? t('小组发布记录', 'Group publication') : agentSource || detail.source || t('个人记忆', 'Private memory')}</dd>
                {shared && <><dt>{t('空间 ID', 'Space ID')}</dt><dd>{detail.provenance?.space}</dd></>}
                {shared && <><dt>{t('追溯范围','Trace scope')}</dt><dd>{t('仅本组发布版。此记录未提供原频道消息链接。查看原消息须在来源频道重新核权。','Group publication only. No original channel message link is available. Check access in the source channel to read the original.')}</dd></>}
                <dt>{t('记录', 'Entry')}</dt><dd>{detail.provenance?.entry ?? detail.id}</dd>
                {!shared && detail.origin && <><dt>{t('原文', 'Origin')}</dt><dd>{detail.origin} {detail.origin_message}</dd></>}
                {detail.updated_at && <><dt>{t('更新', 'Updated')}</dt><dd>{detail.updated_at}</dd></>}
              </dl>
              {!shared && space.owner && space.personal_clients && (!detail.source || detail.source === 'coforge-dm' || agentSource) && detail.version != null && detail.body != null && <>
                <OwnerHistory key={detail.id} path={path+"/"+encodeURIComponent(detail.id)} head={detail.version} request={request} t={t}
                  denied={fail} saved={()=>{setInput("");setTitlesOnly(false);search("")}}/>
                {space.note_access && detail.source!=="coforge-dm" && <NoteAccess key={detail.id+":"+detail.version} entry={detail.id}
                  version={detail.version} agentNote={!!agentSource} request={request} space={space} t={t}/> }
                <button onClick={()=>setEditing(true)}>{t('更正个人记忆','Correct private memory')}</button>
                {editing && <CreateNote path={path+'/'+encodeURIComponent(detail.id)} space={space} request={request} t={t}
                  previous={{title:detail.title,body:detail.body,version:detail.version}}
                  denied={fail} close={()=>setEditing(false)} saved={()=>{setInput('');setTitlesOnly(false);search('')}}/>}
              </>}
              {!shared && space.owner && space.role === 'write' &&
                <button className="mem-primary" onClick={() => setPublishing(true)}><Send size={16} />{t('向小组发布结论', 'Publish a conclusion')}</button>}
              {notice && <p role="status">{notice}</p>}
              {publishing && <Publish path={root + '/' + encodeURIComponent(space.space) + '/publications/' + encodeURIComponent(detail.id)}
                request={request} t={t} denied={fail} close={message => { setPublishing(false); setNotice(message ?? '') }} />}
            </>}
          </>}
      </section>
    </div>}
  </section>
}
