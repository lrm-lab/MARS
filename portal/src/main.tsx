import { useCallback, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { HashRouter, Link, NavLink, Navigate, Route, Routes, useNavigate, useParams } from 'react-router'
import { QueryClient, QueryClientProvider, useQuery, useQueryClient } from '@tanstack/react-query'
import { Button } from 'react-aria-components'
import { ChartNoAxesCombined, Network, HardDrive, BookOpen, ChevronDown, CircleAlert, Languages, LogOut, MonitorSmartphone, Moon, Sun, Users } from 'lucide-react'
import { ApiError, getJSON, spacesPath } from './api'
import type { User, Space, Translate, PanelProps } from './api'
import {DefaultSpace,PersonalAccess} from './PersonalAccess'
import {PrivateSource} from './PrivateSource'
import Memory from './Memory'
import Overview from './Overview'
import PersonalOverview from './PersonalOverview'
import HostedGraph from './HostedGraph'
import Management, {Join, DeviceReview} from './Management'
import CreateSpace from './CreateSpace'
import {prepareDevice,localDevice,prepareLaunch,rememberRoute,groupLogin,uuid,type Invitation} from './launch'
import {connection,FirstConnection,prepareConnection} from './FirstConnection'
import './style.css'

const pages = {
  overview: [ChartNoAxesCombined, '空间总览', 'Overview'],
  memory: [BookOpen, '记忆', 'Memory'],
  graph: [Network, '知识图谱', 'Knowledge graph'],
  access: [Users, '成员与权限', 'Members'],
  clients: [MonitorSmartphone, '客户端', 'Clients'],
} as const
type Page = keyof typeof pages
const hasOverview = (space:Space) => space.kind==='shared' || (space.kind==='user' && space.owner)
const route = (user: User, space: Space, page: Page) =>
  '/w/' + encodeURIComponent(user.workspace_id) + '/' + encodeURIComponent(space.space) + '/' + page

function Panel({ user, space, t, page, invalidate, invite, denyGroup }: Omit<PanelProps, 'request'> &
  {page: Page; invite?:Invitation; denyGroup?:(user:User,id:string)=>void; invalidate: (error: ApiError) => void}) {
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
  if (page==='access' && space.kind==='user' && space.owner && space.dm_agents===true)
    return <PersonalAccess {...props}/>
  if (page === 'overview') {
    if (!denyGroup || !hasOverview(space)) return null
    return space.kind==='shared' ? <Overview {...props} denyGroup={denyGroup}/>
      : <PersonalOverview {...props} denySpace={denyGroup}/>
  }
  if (page === 'graph') return <HostedGraph {...props}/>
  return page === 'memory' ? <Memory {...props}/> : <Management {...props} page={page} invite={invite}/>
}

type Identity = {user: User; items: Space[]; teamSources?:boolean; default_space?:string|null; default_revision?:string; needs_default?:boolean}
async function loadIdentity(signal: AbortSignal, workspace?: string, expected?: User): Promise<Identity> {
  const {user} = await getJSON<{user: User}>('/coforge/session', {signal})
  if (!user?.workspace_id || !user.sub) throw new ApiError(401)
  if (expected && (user.workspace_id!==expected.workspace_id || user.sub!==expected.sub)) throw new ApiError(412)
  if (workspace && workspace !== user.workspace_id) return {user, items:[]}
  const {items,teamSources,default_space,default_revision,needs_default} = await getJSON<Omit<Identity,"user">>(spacesPath, {signal}, user)
  if (!Array.isArray(items)) throw new ApiError(503)
  return {user, items, teamSources,default_space,default_revision,needs_default}
}

function Invite({user,items,t,invite,create,invalidate}: Identity & {
  t:Translate; invite:Invitation; create:React.ReactNode; invalidate:(e:ApiError)=>void
}) {
  const [id,select] = useState('')
  const groups = items.filter(s=>s.owner && s.kind==='shared')
  const group = groups.find(s=>s.space===id)
  return <main className="management">
    <h1>{t('核对邀请','Review invitation')}</h1>
    <p>{t('链接只提供待核对的成员信息。请选择你管理的小组。','The link only suggests a recipient. Choose a group you own.')}</p>
    <p>{invite.kind==='agent'?t('普通 Agent','Agent'):t('真人','Person')} · {invite.member}</p>
    <p className="meta">{user.sub} · {user.workspace_id}</p>
    {groups.length ? <label>{t('你管理的小组','Your groups')}
      <select value={id} onChange={e=>select(e.target.value)}>
        <option value="">{t('请选择小组','Choose a group')}</option>
        {groups.map(g=><option key={g.space} value={g.space}>{g.name} · {g.space}</option>)}
      </select>
    </label> : <p>{t('请先创建协作小组。','Create a shared group first.')}</p>}
    {group && <Panel key={group.space} user={user} space={group} page="access" invite={invite} t={t} invalidate={invalidate}/>}
    <div>{create} <Link to="/" className="legacy">{t('返回空间','Back to spaces')}</Link></div>
  </main>
}

function Workspace({t, refresh, join, privateSource, pair}: {pair?:boolean; t: Translate; refresh: () => void; join?:boolean; privateSource?:boolean}) {
  const params = useParams()
  const client = useQueryClient()
  const navigate = useNavigate()
  const login = groupLogin(params.workspace, params.space, params.page)
  // A denied overview invalidates the entire picker. Don't reopen a rejected
  // group from a lagging list, or navigate to the account's default space.
  const [denied,setDenied] = useState<{user:User; ids:string[]}>()
  const denyGroup = useCallback((user:User,id:string) => {
    setDenied(old=>({user,ids:[...(old?.user.workspace_id===user.workspace_id ? old.ids : []),id]}))
  },[])
  const blocked = denied && denied.user.workspace_id===params.workspace ? denied : undefined
  const identityKey = ['identity',params.workspace,blocked?.ids]
  const session = useQuery({queryKey:identityKey, queryFn:({signal})=>loadIdentity(signal,params.workspace,blocked?.user), retry:false,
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
      {status===403 && <p>{t('请核对当前账号的权限和授权时段，再重新加载。','Check account permissions and the access window, then reload.')}</p>}
      {status===412 && <p>{t('请重新加载，核对当前账号后再确认。','Reload and check your account before confirming.')}</p>}
      {status === 401 ? <>
        <p>{t('请重新登录。未确认的操作需要重新核对。','Sign in again and review any unconfirmed changes.')}</p>
        <a className="primary" href={login?.initial || '/coforge/login'} onClick={login ? undefined : rememberRoute}>{t('使用 CoForge 登录','Sign in with CoForge')}</a>
        <Button onPress={refresh}>{t('已登录，重新加载','Signed in? Reload')}</Button>
      </>
        : <Button className="primary" onPress={refresh}>{t('重新加载','Reload')}</Button>}</main>
  }
  if (!session.data || leaving) return <main className="notice" role="status">{t('正在核对身份…','Checking account…')}</main>
  const {user} = session.data
  const items = blocked ? session.data.items.filter(s=>!blocked.ids.includes(s.space)) : session.data.items
  const back = <Link to="/" className={login?'legacy':'primary'}>{t('查看可用空间','Show available spaces')}</Link>
  if (pair) {
    const target=items.find(item=>item.space===localDevice?.space && item.kind==='shared' && item.published_clients)
    if (!target || !localDevice)
      return <main className="notice" role="alert"><h1>{t('请在本机登录正确的账号后让 Agent 重新发起配对。','Sign in locally with the right account and ask the agent to restart pairing.')}</h1>{back}</main>
    return <DeviceReview user={user} space={target} t={t} device={localDevice}/>
  }
  const retry = login && <a className="primary" href={login.retry}>{t('选择工作区或切换账号','Choose workspace or switch account')}</a>
  if (params.workspace && params.workspace !== user.workspace_id)
    return <main className="notice" role="alert">
      <h1>{t('此链接属于其他工作区','This link belongs to another workspace')}</h1>
      {login && <>
        <dl className="workspace-info">
          <dt>{t('当前工作区','Current workspace')}</dt><dd>{user.workspace_slug || user.workspace_id}</dd>
          <dt>{t('目标工作区 ID','Target workspace ID')}</dt><dd>{params.workspace}</dd>
        </dl>
        <p>{t('请在 CoForge 选择目标工作区。若账号不对，请在授权页退出后换账号登录。',
          'Choose the target workspace in CoForge. To switch accounts, sign out on the authorization page and sign in again.')}</p>
        {retry}
      </>}
      {back}
    </main>
  if (privateSource) return <PrivateSource key={JSON.stringify([user.workspace_id,user.sub])} teamSources={session.data.teamSources} user={user} t={t}/>
  const privateLink=<NavLink className="private-nav legacy" to={'/private/'+encodeURIComponent(user.workspace_id)}>
    <HardDrive size={18} aria-hidden/>{t('Agent 私有记忆','Agent private memory')}</NavLink>
  if (join && params.space) {
    const target = params.space
    if (!uuid.test(target))
      return <main className="notice" role="alert">{t('链接无效','Invalid link')}{back}</main>
    const existing = items.find(s=>s.space===target)
    if (existing) return <Navigate replace to={route(user,existing,'memory')}/>
    return <Join key={target} user={user} space={target} t={t}/>
  }
  const signOut = async () => {
    setLeaving(true)
    try {
      await getJSON('/coforge/logout', {method:'POST'}, user)
      location.replace('/app/')
    } catch { setFailure(new ApiError(0)) }
  }
  const create = <CreateSpace key={JSON.stringify(params)} user={user} items={items} t={t} invalidate={setFailure}
    created={(items,saved)=>{
      client.setQueryData(identityKey,{...session.data,items})
      if (!params.member) navigate(route(user,saved,'memory'))
    }}/>
  if (params.member) {
    const {member,kind,role} = params
    if (!uuid.test(member) || (kind!=='user' && kind!=='agent') || (role!=='read' && role!=='write'))
      return <main className="notice" role="alert">{t('链接无效','Invalid link')}{back}</main>
    return <Invite key={JSON.stringify(params)} user={user} items={items} t={t} create={create}
      invalidate={setFailure} invite={{member,kind,role}}/>
  }
  const space = items.find(item => item.space === params.space)
  if (params.page==='overview' && !space && !connection) {
    const groups = items.filter(s=>s.kind==='shared')
    return <main className="notice" role="alert">
      <h1>{t('页面不存在或无权访问','Page missing or access denied')}</h1>
      {groups.length>0 && <label style={{maxWidth:'100%'}}>{t('选择其他小组','Choose another group')}
        <select id="space" value="" onChange={e=>{
          const next = groups.find(s=>s.space===e.target.value)
          if (next) navigate(route(user,next,'overview'))
        }}>
          <option disabled value="">{t('请选择小组','Choose a group')}</option>
          {groups.map(g=><option key={g.space} value={g.space}>{g.name} · {g.space}</option>)}
        </select>
      </label>}
      <Button onPress={refresh}>{t('重新加载','Reload')}</Button>{retry}
    </main>
  }
  if (login && !space && !connection)
    return <main className="notice" role="alert">
      <h1>{t('页面不存在或无权访问','Page missing or access denied')}</h1>
      <p>{t('请确认账号有权访问此小组。换账号时，请在 CoForge 授权页退出后重新登录。','Check your group access. To switch accounts, sign out on the CoForge authorization page and sign in again.')}</p>
      {retry}{back}
    </main>
  if (!params.space && session.data.needs_default===true)
    return <DefaultSpace items={items} user={user} t={t} revision={session.data.default_revision || ''}
      done={refresh} fail={setFailure}/>
  if (connection) return <FirstConnection request={connection} user={user} items={items} t={t}/>
  if (!items.length) return <main className="notice"><h1>{t('还没有可用空间','No spaces yet')}</h1>
    <p className="meta">{user.sub} · {user.workspace_id}</p>
    {create}{privateLink}<Button onPress={signOut}>{t('退出登录','Sign out')}</Button></main>
  if (!params.space) {
    const home=session.data.default_space===undefined ? items[0] :
      items.find(s=>s.space===session.data?.default_space && s.owner && s.kind==='user' && s.is_default)
    if (!home) return <main className="notice" role="alert"><p>{t('无法核实默认空间。','Default space unavailable.')}</p>
      <Button onPress={refresh}>{t('重新加载','Reload')}</Button></main>
    return <Navigate replace to={route(user,home,'memory')}/>
  }
  if (!space || (params.page==='overview' && !hasOverview(space)) || (params.page==='graph' && !space.graph) || !Object.hasOwn(pages, params.page ?? ''))
    return <main className="notice" role="alert"><h1>{t('页面不存在或无权访问','Page missing or access denied')}</h1>{back}</main>
  const page = params.page as Page
  const personal=space.kind==='user' && space.owner && space.dm_agents===true
  const pageName=(key:Page)=>key==='overview' && space.kind==='user' ? t('个人总览','Personal overview')
    : key==='access' && personal?t('Agent 授权','Agent access'):t(pages[key][1],pages[key][2])
  const names = new Set<string>()
  const duplicates = new Set<string>()
  for (const item of items) {
    if (names.has(item.name)) duplicates.add(item.name)
    names.add(item.name)
  }
  return <div className="layout">
    <aside>
      <div className="picker">
        <div className="picker-title"><label htmlFor="space">{t('记忆空间','Space')}</label>{create}</div>
        <div className="select-wrap">
          <select id="space" value={space.space} onChange={e => {
            const next = items.find(s => s.space === e.target.value)
            if (next) navigate(route(user,next,(page==='graph' && !next.graph) || (page==='overview' && !hasOverview(next))?'memory':page))
          }}>
            {items.map(item => <option key={item.space} value={item.space}>{item.name}
              {duplicates.has(item.name) ? ' · ' + item.space : ''}</option>)}
          </select><ChevronDown size={16} aria-hidden/>
        </div>
      </div>
      <nav aria-label={t('空间页面','Space pages')}>
        {(Object.keys(pages) as Page[]).map(key => {
          if (key==='overview' && !hasOverview(space)) return null
          if (key==='graph' && !space.graph) return null
          const [Icon] = pages[key]
          return <NavLink key={key} to={route(user,space,key)}><Icon size={18} aria-hidden/>{pageName(key)}</NavLink>
        })}
        {privateLink}
      </nav>
      <details className="account-info">
        <summary>{t('账号信息','Account details')}</summary>
        <p>{t('工作区','Workspace')} · {user.workspace_id}</p>
        <p>{t('用户 ID','User ID')} · {user.sub}</p>
      </details>
      <div className="account"><span>{user.name || user.sub}</span>
        <Button onPress={signOut} aria-label={t('退出登录','Sign out')}><LogOut size={18}/></Button>
      </div>
    </aside>
    <main id="content">
      <div className="heading"><div><p className="meta">{space.name} / {space.kind==='shared'?t('小组空间','Shared'):t('私有空间','Private')}</p>
        <h1>{pageName(page)}</h1></div>
        <span className="meta">{space.owner?t('空间所有者','Owner'):space.role==='write'?t('读写','Editor'):t('只读','Reader')}</span></div>
      <Panel key={JSON.stringify([user.workspace_id,user.sub,space.space,page])}
        user={user} space={space} page={page} t={t} invalidate={setFailure} denyGroup={denyGroup}/>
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
    <Route path="/invalid" element={<main className="notice" role="alert"><h1>{props.t('链接无效','Invalid link')}</h1><Link to="/">{props.t('返回空间','Back to spaces')}</Link></main>}/>
    <Route path="/pair" element={<Workspace {...props} pair/>}/>
    <Route path="/workspace/:workspace" element={<Workspace {...props}/>}/>
    <Route path="/invite/:workspace/:kind/:member/:role" element={<Workspace {...props}/>}/>
    <Route path="/private/:workspace" element={<Workspace {...props} privateSource/>}/>
    <Route path="/join/:workspace/:space" element={<Workspace {...props} join/>}/>
    <Route path="/w/:workspace/:space/:page" element={<Workspace {...props}/>}/>
    <Route path="*" element={<Navigate replace to="/"/>}/>
  </Routes></QueryClientProvider>
}
if (!prepareConnection()) {
  prepareDevice()
  prepareLaunch()
  createRoot(document.getElementById('root')!).render(<HashRouter><App/></HashRouter>)
}
