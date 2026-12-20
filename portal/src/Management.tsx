import {useEffect, useRef, useState} from 'react'
import {DeviceHistory} from './DeviceHistory'
import {Link} from 'react-router'
import {useQuery} from '@tanstack/react-query'
import {Laptop, ShieldCheck, UserRound} from 'lucide-react'
import {ApiError, getJSON, spacesPath, type PanelProps, type Space, type User, type Translate} from './api'
import {forgetDevice,uuid, type LocalDevice, type Invitation} from './launch'
import './management.css'

type Role = 'read'|'write'
type Member = {member:string; role:Role; kind?:'agent'|'user'|'app_agent'}
type Application = Member & {request:string; space:string; workspace:string; name:string; expires:number}
type Device = {credential:string; name:string; role:Role|'published'|'personal'|'personal-write'}
type Decision = {action:string; detail:string; apply:()=>Promise<void>}
function errorText(e:unknown,t:Translate) {
  if (e instanceof ApiError) {
    if (e.status===409) return t('申请或授权已变化，请重新核对。','Request or access changed. Review again.')
    if ([400,404].includes(e.status)) return t('此功能未开放或无权操作。','Feature unavailable or access denied.')
    if ([401,403,412].includes(e.status)) return t('身份已变化，请重新登录。','Account changed. Sign in again.')
  }
  return t('操作结果未知，请刷新后核对。','Outcome unknown. Reload to verify.')
}
function roleLabel(role:Device['role'],t:Translate) {
  if (role==='personal-write') return t('读当前个人记忆（含 Agent 委托记录），新增、更正与撤回手写记录','Read current notes including delegated Agent notes, create, correct and withdraw direct notes')
  if (role==='personal') return t('个人记忆 · 仅读当前版本','Personal notes · Current versions only')
  if (role==='published') return t('仅已发布结论 · 只读','Published conclusions only · Read only')
  return role==='write'?t('读写','Read and write'):t('只读','Read only')
}
function Confirm({choice,scope,t,finish,device}:{device?:boolean;choice:Decision;scope:string;t:Translate;finish:(error?:unknown)=>void}) {
  const ref = useRef<HTMLDialogElement>(null)
  const [busy,setBusy] = useState(false)
  useEffect(()=>{ref.current?.showModal()},[])
  return <dialog className="review" aria-labelledby="action" ref={ref}
    onCancel={e=>{e.preventDefault();if (!busy) finish()}}>
    <h2 id="action">{choice.action}</h2>
    <p>{choice.detail}</p><p className="meta">{scope}</p>
    {device && <DeviceHistory t={t}/>}
    <div className="review-actions">
      <button disabled={busy} onClick={()=>finish()}>{t('取消','Cancel')}</button>
      <button className="primary" disabled={busy} onClick={async()=>{
        setBusy(true)
        try {await choice.apply();finish()} catch(e) {finish(e)}
      }}>{busy?t('处理中…','Saving…'):t('确认','Confirm')}</button>
    </div>
  </dialog>
}

export function Join({space,user,t}:{space:string;user:User;t:Translate}) {
  const [role,setRole] = useState<Role>('read')
  const [choice,setChoice] = useState<Decision>()
  const [sent,setSent] = useState(false)
  const [error,setError] = useState('')
  const [scope] = useState(()=>new AbortController())
  useEffect(()=>()=>scope.abort(),[scope])
  return <main className="notice management">
    <h1>{t('申请加入小组','Request group access')}</h1>
    <p>{user.name} · {user.sub}</p><p>{user.workspace_id} / {space}</p>
    {sent ? <p role="status">{t('已提交，等待组主审核。','Submitted for owner review.')}</p> : <>
      <p>{t('链接只指定小组。请核对组 ID，提交后仍需组主批准。','Verify the group ID. Opening this link grants no access.')}</p>
      <label>{t('申请权限','Requested access')}
        <select value={role} onChange={e=>setRole(e.target.value as Role)}>
          <option value="read">{roleLabel('read',t)}</option><option value="write">{roleLabel('write',t)}</option>
        </select>
      </label>
      {error && <p role="alert">{error}</p>}
      <button className="primary" onClick={()=>setChoice({action:t('核对申请','Review request'),
        detail:user.sub+' · '+roleLabel(role,t),apply:async()=>{
          const receipt = await getJSON<{space:string;role:Role;request:string}>(spacesPath+'/'+encodeURIComponent(space)+'/applications',
            {method:'POST',signal:scope.signal,body:JSON.stringify({role})},user)
          if (!receipt.request || receipt.space!==space || receipt.role!==role) throw new Error()
          setSent(true)
        }})}>{t('核对申请','Review request')}</button>
    </>}
    <Link to="/" className="legacy">{t('返回空间','Back to spaces')}</Link>
    {choice && <Confirm choice={choice} t={t} scope={user.workspace_id+' / '+space}
      finish={e=>{setChoice(undefined);if(e)setError(errorText(e,t))}}/>}
  </main>
}

type Kind = NonNullable<Member['kind']>
function memberLabel(kind:Kind,t:Translate) {
  return kind==='app_agent'?t('App 读者','App reader'):kind==='agent'?t('普通 Agent','Agent'):t('真人','Person')
}

function DirectGrant({user,t,items,invite,review,reader=false}:{
  reader?:boolean
  user:User; t:Translate; items:Member[]; invite?:Invitation; review:(member:Member)=>void
}) {
  const [kind,setKind] = useState<Kind|''>(reader?'app_agent':invite?.kind || '')
  const [id,setId] = useState(invite?.member || '')
  const [role,setRole] = useState<Role>(invite?.role || 'read')
  const member = id.trim()
  const app = kind==='app_agent'
  const duplicate = items.some(m=>(m.kind||'user')===kind && m.member===member)
  const self = kind==='user' && user.sub===member
  const other = items.some(m=>(m.kind||'user')!==kind && m.member===member)
  const valid = !!kind && !!member && !/\s/.test(member) && !duplicate && !self
  return <section>
    <h2>{reader?t('直接添加 App 读者','Add an App reader directly'):t('直接授权','Grant access')}</h2>
    <p className="meta">{t('请与对方核对同一工作区内的完整 ID。','Verify the full ID with the recipient in this workspace.')}</p>
    <form data-grant={reader?"app":"member"} className="grant-form" onSubmit={e=>{
      e.preventDefault()
      if (valid && kind) review({member,kind,role:app?'read':role})
    }}>
      <label>{t('成员类型','Recipient type')}
        <select required disabled={!!invite||reader} value={kind} onChange={e=>{setKind(e.target.value as Kind);setId('');setRole('read')}}>
          {!reader && <option disabled value="">{t('请选择真人或普通 Agent','Choose person or Agent')}</option>}
          {(reader?['app_agent'] as const:['user','agent'] as const).map(k=><option value={k} key={k}>{memberLabel(k,t)}</option>)}
        </select>
      </label>
      <label>{!kind?t('接收人 ID','Recipient ID'):kind==='user'?t('CoForge 用户 ID','CoForge user ID'):'CoForge Agent ID'}
        <input disabled={!kind} required maxLength={200} autoComplete="off" spellCheck={false} readOnly={!!invite} value={id}
          onChange={e=>setId(e.target.value)}/>
      </label>
      <label>{t('授予权限','Access level')}
        <select disabled={app||!kind} value={role} onChange={e=>setRole(e.target.value as Role)}>
          <option value="read">{roleLabel('read',t)}</option>
          {!app && <option value="write">{roleLabel('write',t)}</option>}
        </select>
      </label>
      <button className="primary" disabled={!valid}>{app?t('核对 App 读者','Review App reader'):t('核对授权','Review grant')}</button>
    </form>
    {app && <p>{roleLabel('published',t)}</p>}
    {kind==='agent' && <p>{t('普通 Agent 授权不开放 App 读取，也不会启用自动召回。','Agent membership does not grant App access or enable automatic recall.')}</p>}
    {kind==='user' && <p>{t('只填真人账号 ID。此处无法从 ID 判断身份。为 Agent 授权请使用对应入口。','Use a person’s account ID. The ID alone cannot verify identity. Use the Agent or App reader controls for Agents.')}</p>}
    {other && <p role="alert">{t('该 ID 还有其他类型的授权，请分别核对和撤销。','This ID has another grant type. Review and revoke each separately.')}</p>}
    {self && <p role="alert">{t('你已经是组主。','You already own this group.')}</p>}
    {duplicate && <p role="alert">{t('此成员已有授权，请在成员列表修改。','Already granted. Change access in the member list.')}</p>}
  </section>
}

type PendingInvite = {space:string; member:string; invite:string; expires:number}

function AgentInvites({space,t,request,items,readers,review,notify}:Pick<PanelProps,'space'|'t'|'request'> & {
  items:PendingInvite[]; readers:Member[]; review:(choice:Decision)=>void; notify:(message:[string,string])=>void
}) {
  const [input,setInput] = useState('')
  const [copyStatus,setCopyStatus] = useState<{id:string;manual:boolean}>()
  const [now,setNow] = useState(Date.now)
  useEffect(()=>{
    const next = Math.min(...items.map(i=>i.expires*1000).filter(ms=>ms>now))
    if (!Number.isFinite(next)) return
    const timer = window.setTimeout(()=>setNow(Date.now()),Math.max(0,next-Date.now()))
    return ()=>window.clearTimeout(timer)
  },[items,now])
  const member = input.trim().toLowerCase()
  const base = spacesPath+'/'+encodeURIComponent(space.space)+'/agent-invites'
  const pending = items.filter(i=>i.space===space.space && uuid.test(i.member) && uuid.test(i.invite) && i.expires*1000>now)
  const expired = items.filter(i=>i.space===space.space && uuid.test(i.member) && i.expires*1000<=now)
  const granted = readers.some(r=>r.kind==='app_agent' && r.member===member)
  const duplicate = pending.some(i=>i.member===member)
  const valid = uuid.test(member) && !granted && !duplicate
  const rules = t('此 Agent 只能读取本组已有和后续发布的内容。领取后可在下方撤销读权。',
    'This Agent gets read-only access to current and future publications from this group. Revoke access below after joining.')
  function instruction(invite:string) {
    const args = 'spaces.join --param space='+space.space+' --param invite='+invite+' --idempotency-key '+invite
    return t(
      '请用你自己的 CoForge 身份和服务地址为 '+location.origin+' 的 MARS App，使用该应用的实际键，通过 coforge app invoke 调用 '+args+'，再用 spaces.list 核对小组，用 memory.search 查一条已发布记录，将同一条出处的 space、entry、revision 分别作为 memory.read 的 space、id、revision 核对，只回复加入和读回状态，不转发正文。',
      'Use your own CoForge identity and the installed MARS App at '+location.origin+' with its actual key to call coforge app invoke for '+args+', then check the group with spaces.list and one publication with memory.search. Pass its provenance space, entry and revision as memory.read space, id and revision. Report only the join and read status, without quoting content.')
  }
  return <section className="agent-invites agent-flow">
    <h2><ShieldCheck size={20}/>{t('邀请 CoForge Agent','Invite a CoForge Agent')}</h2>
    <p className="meta">{t('核对同一工作区内已启用 MARS 的 Agent。邀请在 24 小时内有效，频道成员不会自动加入。',
      'Check the Agent has MARS enabled in this workspace. Invitations expire after 24 hours. Channel members do not join automatically.')}</p>
    <form onSubmit={e=>{
      e.preventDefault()
      if (!valid) return
      review({action:t('确认邀请 Agent','Confirm Agent invitation'),detail:member+' · '+rules+' '+t('24 小时内领取。','Accept within 24 hours.'),
        apply:async()=>{
          const row = await request<PendingInvite>(base,{method:'POST',body:JSON.stringify({member})})
          if (row.space!==space.space || row.member!==member || !uuid.test(row.invite)) throw new Error()
          notify(['邀请已创建。请将下方指令私发给指定 Agent。','Invitation created. Send the instruction privately to the selected Agent.'])
        }})
    }}>
      <label>{t('接收 Agent 的完整 ID','Recipient Agent ID')}
        <input required autoComplete="off" spellCheck={false} maxLength={200} placeholder="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
          value={input} onChange={e=>setInput(e.target.value)}/></label>
      <button className="primary" disabled={!valid}>{t('核对邀请','Review invitation')}</button>
    </form>
    {member && !valid && <p role="alert">{granted?t('该 Agent 已是 App 读者。','Already an App reader.'):
      duplicate?t('已有待领取邀请。','An invitation is already pending.'):t('请填写完整的 Agent UUID。','Enter the complete Agent UUID.')}</p>}
    <p className="meta">{rules}</p>
    {!!expired.length && <div role="alert">{expired.map(i=><p key={i.invite}>{i.member}</p>)}
      {t('邀请已过期。请核对已连接列表，再用完整 ID 创建新邀请。','Invitation expired. Check connected Agents, then create a new invitation with the full ID.')}</div>}
    <div className="flow-label">{t('待领取','Pending')} · {pending.length}</div>
    {!pending.length && <p className="meta">{t('没有待领取邀请。若邀请已过期，核对下方名单后重新邀请。','No pending invitations. If one expired, check the list below before inviting again.')}</p>}
    {pending.map(i=>{
      const text = instruction(i.invite)
      const expiry = new Date(i.expires*1000).toLocaleString()
      return <div className="pending-invite" key={i.invite}>
        <strong>{i.member}</strong><p className="meta">{t('待领取，到期时间 ','Pending until ')}{expiry}</p>
        <label>{t('加入指令','Join instruction')}
          <textarea readOnly rows={3} value={text} onFocus={e=>e.target.select()}/></label>
        <div className="review-actions">
          <button className="primary" onClick={async e=>{
            if (i.expires*1000<=Date.now()) {setNow(Date.now());return}
            const field = e.currentTarget.closest('.pending-invite')?.querySelector('textarea')
            try {
              await navigator.clipboard.writeText(text)
              setCopyStatus({id:i.invite,manual:false})
            } catch {
              field?.focus()
              field?.select()
              setCopyStatus({id:i.invite,manual:true})
            }
          }}>{t('复制邀请','Copy invitation')}</button>
          <button onClick={()=>review({action:t('取消待领取邀请','Cancel pending invitation'),detail:i.member+' · '+expiry,
            apply:async()=>{
              const result=await request<{invite:string;cancelled:boolean}>(base+'/'+i.invite,{method:'DELETE'})
              if (result.invite!==i.invite || !result.cancelled) throw new Error()
              notify(['已取消邀请。','Invitation cancelled.'])
            }})}>{t('取消邀请','Cancel invitation')}</button>
        </div>
        {copyStatus?.id===i.invite && (copyStatus.manual
          ? <p role="alert">{t('剪贴板不可用，请手动复制选中的指令。','Clipboard unavailable. Copy the selected instruction manually.')}</p>
          : <p role="status">{t('已复制。请私发给 ','Copied. Send privately to ')+i.member}</p>)}
      </div>
    })}
  </section>
}

async function approveDevice(request:PanelProps['request'],space:Space,name:string,code:string) {
  const grant=await request<Device & {space:string}>(spacesPath+'/'+encodeURIComponent(space.space)+'/clients',
    {method:'POST',body:JSON.stringify({role:'published',name,code})})
  if (grant.space!==space.space || grant.role!=='published' || grant.name!==name ||
      !uuid.test(grant.credential) || 'token' in grant) throw new Error()
}

export function DeviceReview({user,space,t,device}:Pick<PanelProps,'user'|'space'|'t'> & {device:LocalDevice}) {
  const [state,change]=useState<'review'|'pending'|'approved'|'cancelled'|'failed'>('review')
  const [expired,setExpired]=useState(device.expires<=Date.now())
  useEffect(()=>{
    const timer=window.setTimeout(()=>setExpired(true),Math.max(0,device.expires-Date.now()))
    return ()=>window.clearTimeout(timer)
  },[device])
  const clients='/w/'+encodeURIComponent(user.workspace_id)+'/'+space.space+'/clients'
  return <main className="notice management">
    <h1>{t('确认连接这台设备','Confirm this device')}</h1>
    <p>{device.client} · {space.name} · {space.owner?t('组主','Owner'):roleLabel(space.role,t)}</p>
    <p>{user.sub} · {user.workspace_id}</p><p className="meta">{space.space}</p>
    <p>{t('仅确认你刚在本机发起的请求。此设备可读取本组现有和后续发布的结论。','Approve only a request you just started locally. This device can read current and future publications in this group.')}</p>
    {(state==='approved' || (!expired && (state==='review'||state==='pending'))) && <DeviceHistory t={t}/>}
    {state==='approved' ? <p role="status">{t('已批准。设备将自动保存并核对读取结果。','Approved. The device will save its profile and verify access.')}</p> :
      state==='cancelled' ? <p role="status">{t('已取消，未授权。','Cancelled. No access granted.')}</p> :
      state==='failed' ? <p role="alert">{t('请检查客户端列表，断开未使用的授权后再试。','Check Clients and disconnect unused grants before retrying.')}</p> :
      expired ? <p role="alert">{t('已过期，请重新发起。','Expired. Start pairing again.')}</p> :
      <div className="review-actions">
        <button disabled={state==='pending'} onClick={()=>{forgetDevice();change('cancelled')}}>{t('取消','Cancel')}</button>
        <button className="primary" disabled={state==='pending'} onClick={async()=>{
          if (Date.now()>=device.expires) {setExpired(true);return}
          change('pending')
          try {
            await approveDevice((path,init)=>getJSON(path,init,user),space,device.client,device.code)
            change('approved')
          } catch { change('failed') }
          finally {forgetDevice()}
        }}>{t('确认只读连接','Confirm read-only access')}</button>
      </div>}
    <Link to={clients}>{t('查看客户端','View clients')}</Link>
  </main>
}

function PublishedPairing({user,space,t,request,review,notify}:Pick<PanelProps,'user'|'space'|'t'|'request'> & {
  review:(choice:Decision)=>void; notify:(message:[string,string])=>void
}) {
  const [device,setDevice] = useState('')
  const [code,setCode] = useState('')
  const [copy,setCopy] = useState<'copied'|'manual'>()
  const instructionRef = useRef<HTMLTextAreaElement>(null)
  useEffect(()=>setCopy(undefined),[t])
  const name = device.trim()
  const match = /^G1\.([a-f0-9-]{36})\.([0-9]{10})\.[a-f0-9]{64}\.[a-f0-9]{64}$/.exec(code)
  const expires = Number(match?.[2])*1000
  const [now,setNow] = useState(Date.now)
  useEffect(()=>{
    if (!Number.isFinite(expires) || expires<=now) return
    const timer=window.setTimeout(()=>setNow(Date.now()), Math.min(600000,Math.max(0,expires-Date.now())))
    return ()=>window.clearTimeout(timer)
  },[expires,now])
  const correct = match?.[1]===space.space
  const valid = correct && expires>now
  const command = '~/.local/bin/mars pair-published '+location.origin+' '+space.space
  const instruction = t(
    '请在本机检查 ~/.local/bin/mars --help 是否支持 --browser，缺少时按 MARS 官方说明校验并安装获准的兼容包，然后由你执行 '+command+' --browser CLIENT（将 CLIENT 换成你所在的 Pi 或 Codex），保持进程等待我在本机浏览器确认，自动保存后只报告读回的组、条目 ID 和版本或空组状态；不要输出配对码、密钥、正文或改日常配置，缺少兼容包或浏览器时停止并说明原因。',
    'Check ~/.local/bin/mars --help for --browser, verify and install an approved compatible package per the official MARS guide if needed, then run '+command+' --browser CLIENT yourself (replace CLIENT with Pi or Codex for your client), wait for my local browser confirmation and automatic save, and report only the verified group, entry ID and revision or empty status. Never print codes, keys or content or change daily settings. Stop if the package or local browser is unavailable.')
  return <section className="published-pair">
    <h3>{t('连接独立 Pi 或 Codex','Pair Pi or Codex')}</h3>
    <p>{t('每台设备单独确认，只能读取本组现有和后续发布的内容。','Approve each device separately for read-only access to current and future publications in this group.')}</p>
    <label>{t('设备接入指令','Device instructions')}
      <textarea ref={instructionRef} rows={4} readOnly value={instruction} onFocus={e=>e.target.select()}/></label>
    <button onClick={async()=>{
      try {
        await navigator.clipboard.writeText(instruction)
        setCopy('copied')
      } catch {
        instructionRef.current?.focus()
        instructionRef.current?.select()
        setCopy('manual')
      }
    }}>{t('复制接入指令','Copy instructions')}</button>
    {copy==='copied' && <p role="status">{t('已复制接入指令。','Instructions copied.')}</p>}
    {copy==='manual' && <p role="alert">{t('请手动复制选中的指令。','Copy the selected instructions manually.')}</p>}
    <p className="meta">{t('将指令发给目标设备上的 Agent，在该机已登录的浏览器中核对并确认。','Send the instruction to your agent and confirm in the signed-in browser on that device.')}</p>
    <details className="manual-device">
    <summary>{t('手动配对','Pair manually')}</summary>
    <p className="meta">{t('在自己的设备上运行以下命令。配对码 10 分钟内有效，只确认自己生成的码。','Run on your own device. Only approve a code you generated. It expires in 10 minutes.')}</p>
    <code>{command}</code>
    <a href="https://github.com/lrm-lab/MARS/blob/main/docs/install.md" target="_blank" rel="noreferrer">{t('安装与版本说明','Installation and versions')}</a>
    <form onSubmit={e=>{
      e.preventDefault()
      if (!valid || !name || expires<=Date.now()) {setNow(Date.now());return}
      review({action:t('确认设备只读本组发布内容','Confirm published-only access'),
        detail:[user.sub,space.owner?t('组主','Owner'):roleLabel(space.role,t),name,
          roleLabel('published',t),code.slice(-12),new Date(expires).toLocaleString()].join(' · '),
        apply:async()=>{
          if (expires<=Date.now()) throw new ApiError(409)
          await approveDevice(request,space,name,code)
          setCode('');setDevice('')
          notify(['已批准。请核对设备终端显示的配置路径和授权 ID。如未保存，请断开后重新配对。',
                  'Approved. Check the profile path and grant ID in your terminal. If saving failed, disconnect and pair again.'])
        }})
    }}>
      <label>{t('设备名称','Device name')}<input required maxLength={80} value={device} onChange={e=>setDevice(e.target.value)}/></label>
      <label>{t('小组配对码','Group pairing code')}<input type="password" autoComplete="off" required maxLength={220}
        value={code} onChange={e=>{setCopy(undefined);setCode(e.target.value.trim());setNow(Date.now())}}/></label>
      <button className="primary" disabled={!valid || !name}>{t('核对设备','Review device')}</button>
    </form>
    {code && !valid && <p role="alert">{correct?t('配对码已过期，请重新运行命令。','Code expired. Run the command again.'):
      t('请核对配对码和当前小组。','Check the pairing code and current group.')}</p>}
    </details>
  </section>
}

export default function Management({user,space,request,t,page,invite}:PanelProps & {page:'access'|'clients'; invite?:Invitation}) {
  const group = space.kind==='shared'
  const owner = group && space.owner
  const clients = page==='clients'
  const base = spacesPath+'/'+encodeURIComponent(space.space)
  const [choice,setChoice] = useState<Decision>()
  const [notice,setNotice] = useState<string|[string,string]>('')
  const [error,setError] = useState('')
  const [device,setDevice] = useState('')
  const [code,setCode] = useState('')
  const writeCode = space.personal_writes && code.startsWith('M2.'+space.space+'.') && /^M2\.[a-f0-9-]{36}\.[a-f0-9]{64}$/.test(code)
  const deviceRole = writeCode ? 'personal-write' : 'personal'
  const validCode = writeCode || code.startsWith('M1.'+space.space+'.') && /^M1\.[a-f0-9-]{36}\.[a-f0-9]{64}$/.test(code)
  const [issued,setIssued] = useState<string>()
  const [generation,change] = useState(0)
  function refresh() {change(n=>n+1)}
  const query = <T,>(resource:string, enabled:boolean)=>({
    queryKey:[user.workspace_id,user.sub,space.space,page,resource,generation],
    queryFn:({signal}:{signal:AbortSignal})=>request<{items:T[]}>(base+'/'+resource,{signal}),
    enabled,retry:false,gcTime:0,refetchOnWindowFocus:false,refetchOnReconnect:false
  })
  const members = useQuery(query<Member>('members',owner))
  const apps = useQuery(query<Application>('applications',owner && !clients && !invite))
  const showInvites = owner && !!space.agent_invites && !clients && !invite
  const pending = useQuery(query<PendingInvite>('agent-invites',showInvites))
  const devices = useQuery(query<Device>('clients',clients))
  const scope = user.workspace_id+' / '+space.name+' · '+space.space
  const link = location.origin+'/app/#/join/'+encodeURIComponent(user.workspace_id)+'/'+encodeURIComponent(space.space)
  const approve = (item:Application,action:'approve'|'reject')=>setChoice({
    action:action==='approve'?t('批准申请','Approve request'):t('拒绝申请','Reject request'),
    detail:[item.name,item.member,roleLabel(item.role,t)].join(' · '),
    apply:async()=>{
      const result = await request<{request:string;action:string}>(base+'/applications/'+encodeURIComponent(item.request),
        {method:'POST',body:JSON.stringify({action,member:item.member,role:item.role})})
      if (result.request!==item.request || result.action!==action) throw new Error()
      setNotice(t('审核完成。','Review completed.'))
    }
  })
  function sibling(m:Member) {
    return members.data?.items.some(item=>item.member===m.member && (item.kind||'user')!==(m.kind||'user'))
      ? t(' · 该 ID 还有其他授权，需分别撤销。',' · Other grants for this ID must be revoked separately.') : ''
  }
  function reviewGrant(m:Member, previous?:Role) {
    const kind = m.kind || 'user'
    if (!owner || (kind==='app_agent' && m.role!=='read')) return
    setError('')
    setNotice('')
    const action = previous?t('修改权限','Change access'):t('添加成员','Add member')
    const next = roleLabel(kind==='app_agent'?'published':m.role,t)
    setChoice({action:action+" · "+memberLabel(kind,t),detail:[m.member,
      previous?roleLabel(previous,t)+' → '+next:next].join(' · ')+sibling(m),apply:async()=>{
      const data = {member:m.member,role:m.role,kind,expected_role:previous??null}
      const result = await request<Member>(base+'/members',{method:'POST',body:JSON.stringify(data)})
      if (result.member!==m.member || (result.kind||'user')!==kind || result.role!==m.role) throw new Error()
      setNotice(t('授权已保存。','Access saved.'))
    }})
  }
  function memberRows(app:boolean) {
    if (members.isError) return <p role="alert">{errorText(members.error,t)}</p>
    if (!members.data) return <p role="status">{t('加载中…','Loading…')}</p>
    const rows = members.data.items.filter(m=>(m.kind==='app_agent')===app)
    if (!rows.length) return <p className="meta">{t('暂无授权。','No grants.')}</p>
    return rows.map(m=>{
      const label = memberLabel(m.kind||'user',t)
      return <div key={(m.kind||'user')+m.member} className="grant">
        <UserRound size={18}/><div><b>{label} · {roleLabel(m.role,t)}</b><p>{m.member}</p></div>
        {!app && <button onClick={()=>reviewGrant({...m,role:m.role==='read'?'write':'read'},m.role)}>
          {m.role==='read'?t('改为读写','Make editor'):t('改为只读','Make reader')}</button>}
        <button onClick={()=>setChoice({action:t('撤销授权','Revoke access')+' · '+label,detail:m.member+' · '+roleLabel(m.role,t)+sibling(m),
          apply:async()=>{
            const result = await request<{member:string;role:null;kind?:string}>(base+'/members',
              {method:'POST',body:JSON.stringify({member:m.member,kind:m.kind||'user',role:null,expected_role:m.role})})
            if (result.member!==m.member || result.role!==null || (result.kind||'user')!==(m.kind||'user')) throw new Error()
            setNotice(t('已撤销该授权。','Grant revoked.'))
          }})}>{t('撤销','Revoke')}</button>
      </div>
    })
  }
  const addReader=owner && !clients && !invite && members.data &&
    <DirectGrant reader key={'reader-'+generation} user={user} t={t} items={members.data.items} review={m=>reviewGrant(m)}/>
  if (!clients && !owner) return <p>{group?<><span>{t('仅组主可管理授权。','Only the group owner can manage grants.')}</span> {t('请将接收 Agent 的完整 ID 发给组主，请组主创建邀请。','Send the full Agent ID to the owner to request an invitation.')}</>
    :t('这是你的私有空间，加入小组不会共享个人原文。','This space is private. Joining a group keeps your notes private.')}</p>
  return <div className="management">
    <div className="grant scope-row"><ShieldCheck size={18}/><div>{scope}</div>
      <button onClick={()=>{setError('');setNotice('');refresh()}}>{t('刷新','Refresh')}</button></div>
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{typeof notice==='string'?notice:t(...notice)}</p>}
    {clients && notice && !choice && <DeviceHistory t={t}/>}
    {showInvites && <div className="agent-panel">
    {pending.isError ? <p role="alert">{errorText(pending.error,t)}</p> :
      pending.data && members.data && <AgentInvites key={'agent-invites-'+generation} space={space} t={t} request={request}
        items={pending.data.items} readers={members.data.items} review={setChoice} notify={setNotice}/>}
      <div className="connections"><h2>{t('已连接','Connected')} · {t('CoForge App 读者','CoForge App readers')}</h2>
        {memberRows(true)}{addReader}
        <p className="meta">{t('领取后点「刷新」核对。撤销一名 Agent 不影响其他读者。','Refresh after joining. Revoking one Agent leaves other readers connected.')}</p></div>
    </div>}
    {!clients && members.data && !(invite && notice) && <DirectGrant key={generation} user={user} t={t} items={members.data.items} invite={invite} review={m=>reviewGrant(m)}/>}
    {invite && notice && <Link className="legacy" replace to={'/w/'+encodeURIComponent(user.workspace_id)+'/'+encodeURIComponent(space.space)+'/access'}>
      {t('查看小组成员','View members')}</Link>}
    {invite && members.isPending && <p role="status">{t('正在核对成员…','Checking members…')}</p>}
    {invite && members.isError && <p role="alert">{errorText(members.error,t)}</p>}
    {!clients && !invite && <>
      <section><h2>{t('加入申请','Join requests')}</h2>
        {apps.isError ? <p role="alert">{errorText(apps.error,t)}</p> : !apps.data ? <p>{t('加载中…','Loading…')}</p> : <>
          <label>{t('申请链接 · 需登录和组主批准','Request link · sign-in and approval required')}
            <input readOnly value={link} onFocus={e=>e.target.select()}/></label>
          {!apps.data.items.length && <p className="meta">{t('暂无待审申请。','No pending requests.')}</p>}
          {apps.data.items.map(row=>row.workspace===user.workspace_id && row.space===space.space && row.kind==='user' &&
            <div className="grant" key={row.request}><div><b>{row.name} · {roleLabel(row.role,t)}</b><p>{row.member}</p></div>
              <button onClick={()=>approve(row,'reject')}>{t('拒绝','Reject')}</button>
              <button className="primary" onClick={()=>approve(row,'approve')}>{t('审核','Review')}</button></div>)}
        </>}
      </section>
      <section><h2>{t('成员与普通 Agent','People and Agents')}</h2>{memberRows(false)}</section>
      <section><h2>{t('Agent 默认团队来源 · 关闭','Agent team sources · Off')}</h2>
        <p>{t('无法验证 Agent 所有者。App 读者无权代替普通 Agent。','Agent ownership cannot be verified. App read access does not confer membership.')}</p></section>
    </>}
    {owner && !invite && !showInvites && <section><h2>{t('CoForge App 读者','CoForge App readers')}</h2>{memberRows(true)}{addReader}</section>}
    {clients && <section><h2>{t('我的设备','My devices')}</h2>
      <p className="meta">{t('每台设备独立授权。按授权 ID 区分同名设备。','Each device has a separate grant. Check its ID before revoking.')}</p>
      {devices.isError ? <p role="alert">{errorText(devices.error,t)}</p> : !devices.data ? <p>{t('加载中…','Loading…')}</p> : <>
        {!devices.data.items.length && <p>{t('暂无连接。','No connections.')}</p>}
        {devices.data.items.map(d=><div className="grant" key={d.credential}>
          <Laptop size={18}/><div><b>{d.name}</b><p>{roleLabel(d.role,t)}</p><p>{d.credential}</p></div>
          <button onClick={()=>setChoice({action:t('断开设备','Disconnect device'),detail:d.name+' · '+d.credential+' · '+roleLabel(d.role,t),
            apply:async()=>{
              const result = await request<{revoked:boolean}>(base+'/clients/'+encodeURIComponent(d.credential),{method:'DELETE'})
              if (!result.revoked) throw new Error()
              setNotice(t('已断开该设备。','Device disconnected.'))
            }})}>{t('断开','Disconnect')}</button>
        </div>)}
      </>}
      {!group && space.owner && space.personal_clients && devices.data && <section className="personal-pair">
        <h3>{t('连接个人设备','Pair a personal device')}</h3>
        <p>{t('在自己的设备上，从 MARS 源码目录运行下方命令。每台设备使用新的目录。','Run this command in the MARS repository on your device. Use a new directory per device.')}</p>
        <code>{'python3 connectors/scoped_mcp.py --pair '+location.origin+' '+space.space+' "$HOME/.config/mars/new-device"'}</code>
        <p className="meta">{t('只确认自己生成的配对码。只读设备可读取手写记忆和 Agent 委托记录的当前版，不能写入或查看旧版本。请勿分享设备目录。','Only approve codes from your own devices. Read access includes current direct and delegated notes in this space, without writes or earlier versions. Keep the directory private.')}</p>
        {space.personal_writes && <details>
          <summary>{t('单独授权个人读写','Authorize personal writes separately')}</summary>
          <p>{t('请为每台设备另建目录。设备可读当前个人记忆（含 Agent 委托记录），可新增、更正和撤回手写记录。此配对不含委托记录更正、查看旧版本或发布到小组的权限。',
            'Use a fresh directory per device. Read current personal notes including delegated Agent notes and manage direct notes. Pairing alone does not grant edits to delegated notes, access to earlier versions or group publishing.')}</p>
          <code>{'python3 connectors/scoped_mcp.py --pair-write '+location.origin+' '+space.space+' "$HOME/.config/mars/new-writer"'}</code>
        </details>}
        <form onSubmit={e=>{
          e.preventDefault()
          const name=device.trim()
          if (name && validCode) setChoice({action:writeCode ? t('确认授权设备读写个人记忆','Allow personal device writes') : t('允许设备只读个人记忆','Allow read-only personal access'),
            detail:[user.sub,name,roleLabel(deviceRole,t),code.slice(-12)].join(' · '),apply:async()=>{
              const result=await request<Device & {space:string}>(base+'/clients',{
                method:'POST',body:JSON.stringify({role:deviceRole,name,code})})
              if (!result.credential || result.space!==space.space || result.role!==deviceRole) throw new Error()
              setCode('');setDevice('');setNotice(t('已授权。请在设备上使用 profile.json。','Approved. Use profile.json on your device.'))
            }})
        }}>
          <label>{t('设备名称','Device name')}<input required maxLength={80} value={device} onChange={e=>setDevice(e.target.value)} placeholder="Pi / Codex"/></label>
          <label>{t('配对码','Pairing code')}<input required autoComplete="off" spellCheck={false} value={code} onChange={e=>setCode(e.target.value.trim())}/></label>
          <button className="primary" disabled={!validCode||!device.trim()}>{writeCode ? t('核对读写授权','Review write access') : t('核对设备','Review device')}</button>
        </form>
        {code && !validCode && <p role="alert">{t('请核对配对码和当前空间。','Check the pairing code and current space.')}</p>}
      </section>}
      {group && space.published_clients && <>
        <PublishedPairing user={user} space={space} request={request} t={t} review={setChoice} notify={setNotice}/>
        <details className="manual-device">
          <summary>{t('旧版连接器 · 手动配置','Legacy connector · Manual setup')}</summary>
          {!issued && <form onSubmit={e=>{
            e.preventDefault()
            const name = device.trim()
            if (name) setChoice({action:t('连接设备','Connect device'),detail:name+' · '+roleLabel('published',t),apply:async()=>{
              const result = await request<Device & {token:string;space:string}>(base+'/clients',
                {method:'POST',body:JSON.stringify({role:'published',name})})
              if (!result.token || result.role!=='published' || result.space!==space.space || result.name!==name) throw new Error()
              setIssued(result.token);setDevice('')
            }})
          }}>
            <label>{t('仅允许读取已发布结论','Allow published conclusions only')}
              <input required maxLength={80} value={device} placeholder="Pi / Codex" onChange={e=>setDevice(e.target.value)}/></label>
            <button className="primary" disabled={!device.trim()}>{t('连接设备','Connect device')}</button>
          </form>}
          {issued && <div>{!notice && !choice && <DeviceHistory t={t}/>}<label>{t('仅显示一次，请存入该设备的私有配置。','Shown once. Save in the device’s private configuration.')}
            <input type="password" autoComplete="off" readOnly value={issued} onFocus={e=>e.target.select()}/></label>
            <button onClick={()=>navigator.clipboard.writeText(issued).then(()=>setNotice(t('已复制。','Copied.')),
              ()=>setError(t('无法复制，请检查浏览器权限。','Clipboard unavailable. Check browser permissions.')))}>{t('复制','Copy')}</button>
            <button onClick={()=>setIssued(undefined)}>{t('隐藏','Dismiss')}</button></div>}
        </details>
      </>}
    </section>}
    {choice && <Confirm choice={choice} device={clients} scope={scope} t={t} finish={e=>{
      setChoice(undefined)
      if (e) {setNotice('');setError(errorText(e,t))}
      else setError('')
      refresh()
    }}/>}
  </div>
}
