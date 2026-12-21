// Only legacy launches use tab storage. Space routes travel with the login flow.
// A launch link may suggest a recipient, never a group or a grant.
const key = 'mars-portal-return'
export const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i
export type Invitation = {member:string; kind:'user'|'agent'; role:'read'|'write'}

// Parse the exact fragment query. Never pass a search string, tracking data,
// duplicate fields or untrusted routing instructions through a login.
export function publicationHint(search:string) {
  const match = /^\?entry=([0-9a-f-]{36})&revision=([1-9][0-9]{0,15})$/.exec(search)
  if (match && uuid.test(match[1]) && Number.isSafeInteger(Number(match[2])))
    return {id:match[1],revision:Number(match[2])}
}

export function groupLogin(workspace?:string, space?:string, page?:string, search='') {
  if (!workspace || !space || !uuid.test(workspace) || !uuid.test(space)) return
  const linked = !!page && ['memory','graph','timeline','library'].includes(page)
  if (page && !linked && !['overview','access','clients','documents'].includes(page)) return
  if (search && (!linked || !publicationHint(search))) return
  const ids = workspace.toLowerCase()+'/'+space.toLowerCase()
  const target = '/app/#/'+(page ? 'w/'+ids+'/'+page+search : 'join/'+ids)
  const path = encodeURIComponent(target)
  return {initial:'/coforge/login?return_to='+path, retry:'/coforge/login?retry_to='+path}
}

export function rememberRoute() {
  if (!/^#\/(private|invite|workspace)\//.test(location.hash)) return
  try {
    sessionStorage.setItem(key, JSON.stringify({hash:location.hash, at:Date.now()}))
  } catch { /* Storage is optional. The user can reopen the original link. */ }
}

export function prepareLaunch() {
  let hash = location.hash
  try {
    const saved = sessionStorage.getItem(key)
    sessionStorage.removeItem(key)
    if (!hash && saved) {
      const {hash:hint,at} = JSON.parse(saved)
      if (typeof hint==='string' && /^#\/(private|invite|workspace)\//.test(hint) &&
          Date.now()-at >= 0 && Date.now()-at < 300000) hash = hint
    }
  } catch { /* Continue at the ordinary portal entry. */ }
  if (hash && !hash.startsWith('#/')) {
    const query = new URLSearchParams(hash.slice(1))
    const workspace = query.get('workspace')?.toLowerCase()
    const member = query.get('member')?.toLowerCase()
    const kind = query.get('kind')
    const role = query.get('role')
    hash = '#/invalid'
    if (workspace && uuid.test(workspace)) {
      if (!query.has('member')) hash = '#/workspace/'+workspace
      else if (member && uuid.test(member) && (kind==='agent'||kind==='user') && (role==='read'||role==='write'))
        hash = '#/invite/'+[workspace,kind,member,role].join('/')
    }
  }
  if (hash !== location.hash) history.replaceState(null,'','/app/'+hash)
}

// Only an in-memory handoff from this device may open the one-click review.
// Remove the fragment before routing, logging in or loading any account data.
export type LocalDevice = {client:string; space:string; code:string; expires:number}
export let localDevice:LocalDevice|undefined
export function forgetDevice() { localDevice=undefined }
export function prepareDevice() {
  if (!location.hash.startsWith('#device=')) return
  const params=new URLSearchParams(location.hash.slice(1))
  const client=params.get('device')
  const code=params.get('code') || ''
  const match=/^G1\.([a-f0-9-]{36})\.([0-9]{10})\.[a-f0-9]{64}\.[a-f0-9]{64}$/.exec(code)
  if (/^http:\/\/127\.0\.0\.1:[0-9]+\/$/.test(document.referrer) &&
      (client==='Pi' || client==='Codex') && match && uuid.test(match[1])) {
    localDevice={client, code, space:match[1], expires:Number(match[2])*1000}
  }
  history.replaceState(null,'','/app/#/pair')
  window.addEventListener('hashchange',forgetDevice,{once:true})
  window.addEventListener('pagehide',forgetDevice,{once:true})
}
