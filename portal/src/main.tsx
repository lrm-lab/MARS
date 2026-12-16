import { useCallback, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { HashRouter, Link, NavLink, Navigate, Route, Routes, useNavigate, useParams } from 'react-router'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { Button } from 'react-aria-components'
import { HardDrive, ArrowUpRight, BookOpen, ChevronDown, CircleAlert, Languages, LogOut, MonitorSmartphone, Moon, Sun, Users } from 'lucide-react'
import { ApiError, getJSON, spacesPath } from './api'
import type { User, Space, Translate, PanelProps } from './api'
import {PrivateSource} from './PrivateSource'
import Memory from './Memory'
import Management, {Join} from './Management'
import './style.css'

const pages = {
  memory: [BookOpen, '记忆', 'Memory'],
  access: [Users, '成员与权限', 'Members'],
  clients: [MonitorSmartphone, '客户端', 'Clients'],
} as const
type Page = keyof typeof pages
const route = (user: User, space: Space, page: Page) =>
  '/w/' + encodeURIComponent(user.workspace_id) + '/' + encodeURIComponent(space.space) + '/' + page

function Panel({ user, space, t, page, invalidate }: Omit<PanelProps, 'request'> &
  {page: Page; invalidate: (error: ApiError) => void}) {
  const [scope] = useState(() => new AbortController())
  useEffect(() => () => scope.abort(), [scope])
  const request = useCallback<PanelProps['request']>(async <T,>(path: string, init: RequestInit = {}) => {
    const signal = init.signal ? AbortSignal.any([scope.signal, init.signal]) : scope.signal
    try {
      const result = await getJSON<T>(path, { ...init, signal }, user)
      signal.throwIfAborted()
      return result
    } catch (error) {
      if (!signal.aborted && error instanceof ApiError && [401,403,412].includes(error.status)) invalidate(error)
      throw error
    }
  }, [scope, user, invalidate])
  const props = { user, space, request, t }
  return page === 'memory' ? <Memory {...props}/> : <Management {...props} page={page}/>
}

type Identity = {user: User; items: Space[]; teamSources?:boolean}
async function loadIdentity({signal}: {signal: AbortSignal}): Promise<Identity> {
  const {user} = await getJSON<{user: User}>('/coforge/session', {signal})
  if (!user?.workspace_id || !user.sub) throw new ApiError(401)
  const {items,teamSources} = await getJSON<Omit<Identity,"user">>(spacesPath, {signal}, user)
  if (!Array.isArray(items)) throw new ApiError(503)
  return {user, items, teamSources}
}

function Workspace({t, refresh, join, privateSource}: {t: Translate; refresh: () => void; join?:boolean; privateSource?:boolean}) {
  const params = useParams()
  const navigate = useNavigate()
  const session = useQuery({queryKey:['identity'], queryFn:loadIdentity, retry:false,
    gcTime:0, refetchOnWindowFocus:false, refetchOnReconnect:false, staleTime:Infinity})
  const [failure, setFailure] = useState<ApiError>()
  const [leaving, setLeaving] = useState(false)
  const error = failure || session.error
  if (error) {
    const status = error instanceof ApiError ? error.status : 0
    const message = status === 401 ? t('登录后查看记忆空间','Sign in to view your spaces')
      : status === 403 ? t('没有访问权限','Access denied')
      : status === 412 ? t('账号或工作区已变化','Account or workspace changed')
      : status === 503 ? t('应用暂不可用','App unavailable')
      : t('无法加载空间，请检查网络','Unable to load spaces. Check your connection.')
    return <main className="notice" role="alert"><CircleAlert/><h1>{message}</h1>
      {status === 401 ? <>
        <a className="primary" href="/coforge/login" target="_blank" rel="noopener noreferrer">{t('使用 CoForge 登录','Sign in with CoForge')}</a>
        <p className="meta">{t('登录将在新标签页打开。进入原版后，请回到此页。','Sign in opens a new tab. Return here once the classic portal appears.')}</p>
        <Button onPress={refresh}>{t('已登录，重新加载','Signed in? Reload')}</Button>
      </>
        : <Button className="primary" onPress={refresh}>{t('重新加载','Reload')}</Button>}</main>
  }
  if (!session.data || leaving) return <main className="notice" role="status">{t('正在核对身份…','Checking account…')}</main>
  const {user, items} = session.data
  const back = <Link to="/" className="primary">{t('查看可用空间','Show available spaces')}</Link>
  if (params.workspace && params.workspace !== user.workspace_id)
    return <main className="notice"><h1>{t('此链接属于其他工作区','This link belongs to another workspace')}</h1>{back}</main>
  if (privateSource) return <PrivateSource key={JSON.stringify([user.workspace_id,user.sub])} teamSources={session.data.teamSources} user={user} t={t}/>
  const privateLink=<NavLink className="private-nav legacy" to={'/private/'+encodeURIComponent(user.workspace_id)}>
    <HardDrive size={18} aria-hidden/>{t('Agent 私有记忆','Agent private memory')}</NavLink>
  if (join && params.space) {
    const target = params.space
    if (!/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(target))
      return <main className="notice" role="alert">{t('链接无效','Invalid link')}{back}</main>
    const existing = items.find(s=>s.space===target)
    if (existing) return <Navigate replace to={route(user,existing,'memory')}/>
    return <Join key={target} user={user} space={target} t={t}/>
  }
  if (!items.length) return <main className="notice"><h1>{t('还没有可用空间','No spaces yet')}</h1>
    <a href="/" className="primary">{t('在原版中创建空间','Create a space in the classic portal')}</a>{privateLink}</main>
  if (!params.space) return <Navigate replace to={route(user,items[0],'memory')}/>
  const space = items.find(item => item.space === params.space)
  if (!space || !Object.hasOwn(pages, params.page ?? ''))
    return <main className="notice" role="alert"><h1>{t('页面不存在或无权访问','Page missing or access denied')}</h1>{back}</main>
  const page = params.page as Page
  const names = new Set<string>()
  const duplicates = new Set<string>()
  for (const item of items) {
    if (names.has(item.name)) duplicates.add(item.name)
    names.add(item.name)
  }
  const signOut = async () => {
    setLeaving(true)
    try {
      await getJSON('/coforge/logout', {method:'POST'}, user)
      location.replace('/app/')
    } catch { setFailure(new ApiError(0)) }
  }
  return <div className="layout">
    <aside>
      <div className="picker">
        <label htmlFor="space">{t('记忆空间','Space')}</label>
        <div className="select-wrap">
          <select id="space" value={space.space} onChange={e => {
            const next = items.find(s => s.space === e.target.value)
            if (next) navigate(route(user,next,page))
          }}>
            {items.map(item => <option key={item.space} value={item.space}>{item.name}
              {duplicates.has(item.name) ? ' · ' + item.space : ''}</option>)}
          </select><ChevronDown size={16} aria-hidden/>
        </div>
      </div>
      <nav aria-label={t('空间页面','Space pages')}>
        {(Object.keys(pages) as Page[]).map(key => {
          const [Icon,zh,en] = pages[key]
          return <NavLink key={key} to={route(user,space,key)}><Icon size={18} aria-hidden/>{t(zh,en)}</NavLink>
        })}
        {privateLink}
      </nav>
      <div className="account"><span>{user.name || user.sub}</span>
        <Button onPress={signOut} aria-label={t('退出登录','Sign out')}><LogOut size={18}/></Button>
      </div>
    </aside>
    <main id="content">
      <div className="heading"><div><p className="meta">{space.name} / {space.kind==='shared'?t('小组空间','Shared'):t('私有空间','Private')}</p>
        <h1>{t(pages[page][1],pages[page][2])}</h1></div>
        <span className="meta">{space.owner?t('空间所有者','Owner'):space.role==='write'?t('读写','Editor'):t('只读','Reader')}</span></div>
      <Panel key={JSON.stringify([user.workspace_id,user.sub,space.space,page])}
        user={user} space={space} page={page} t={t} invalidate={setFailure}/>
    </main>
  </div>
}

function App() {
  const [dark,setDark] = useState(matchMedia('(prefers-color-scheme: dark)').matches)
  const [zh,setZh] = useState(!navigator.language.startsWith('en'))
  const [generation,refresh] = useState(0)
  const [hidden,setHidden] = useState(document.hidden)
  const t = useCallback<Translate>((cn,en) => zh?cn:en,[zh])
  useEffect(() => {
    document.documentElement.lang = zh?'zh-CN':'en'
    document.documentElement.dataset.theme = dark?'dark':'light'
    document.title = t('MARS · 记忆空间','MARS · Memory spaces')
  },[dark,zh,t])
  useEffect(() => {
    const reset = () => {setHidden(document.hidden); refresh(x=>x+1)}
    const restore = (e:PageTransitionEvent) => { if (e.persisted) reset() }
    document.addEventListener('visibilitychange',reset)
    window.addEventListener('pageshow',restore)
    return () => {document.removeEventListener('visibilitychange',reset); window.removeEventListener('pageshow',restore)}
  },[])
  return <>
    <header><Link to="/" className="brand"><span aria-hidden/>MARS</Link>
      <a className="classic" href="/">{t('原版','Classic')} <ArrowUpRight size={14}/></a>
      <Button aria-label={t('切换为英文','Switch to Chinese')} onPress={()=>setZh(!zh)}><Languages size={18}/>{zh?'EN':'ZH'}</Button>
      <Button aria-label={dark?t('浅色','Light'):t('深色','Dark')} onPress={()=>setDark(!dark)}>{dark?<Sun size={19}/>:<Moon size={19}/>}</Button>
    </header>
    {!hidden && <Session key={generation} t={t} refresh={()=>refresh(n=>n+1)}/>}
  </>
}

function Session(props:{t:Translate;refresh:()=>void}) {
  const [client] = useState(()=>new QueryClient())
  useEffect(()=>()=>client.clear(),[client])
  return <QueryClientProvider client={client}><Routes>
    <Route path="/" element={<Workspace {...props}/>}/>
    <Route path="/private/:workspace" element={<Workspace {...props} privateSource/>}/>
    <Route path="/join/:workspace/:space" element={<Workspace {...props} join/>}/>
    <Route path="/w/:workspace/:space/:page" element={<Workspace {...props}/>}/>
    <Route path="*" element={<Navigate replace to="/"/>}/>
  </Routes></QueryClientProvider>
}
createRoot(document.getElementById('root')!).render(<HashRouter><App/></HashRouter>)
