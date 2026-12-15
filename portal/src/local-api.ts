import type {Translate} from './api'

type Write = {method?: string; data?: unknown}
export type LocalProps = {
  space: string
  selected: string
  models: {chat:boolean; semantic:boolean}
  open: (view:string, id?:string)=>void
  t: Translate
  request: <T>(path:string, params?:Record<string,string|number>)=>Promise<T>
  api: <T>(path:string, options?:Write)=>Promise<T>
}

// Writes are serialized before dispatch. Navigating away invalidates their UI
// response, but cannot move a submitted operation to the newly selected space.
export function localRequests(space:string, signal:AbortSignal, denied?:()=>void): Pick<LocalProps,'api'|'request'> {
  async function api<T>(path:string, options:Write = {}):Promise<T> {
    signal.throwIfAborted()
    const url = new URL('/api/'+path,location.origin)
    const data = options.data
    if (!url.pathname.startsWith('/api/') || url.searchParams.getAll('space').some(id=>id!==space)
        || (data && typeof data === 'object' && 'space' in data && data.space !== space))
      throw new Error('Space mismatch')
    const headers = new Headers({'X-Ledger-Session':document.querySelector<HTMLMetaElement>('meta[name=ledger-session]')!.content})
    if (data !== undefined) headers.set('Content-Type','application/json')
    const res = await fetch(url,{method:options.method, body:JSON.stringify(data), headers,
      signal:options.method && options.method !== 'GET' ? undefined : signal, redirect:'error', mode:'same-origin'})
    signal.throwIfAborted()
    if ([401,403,412].includes(res.status)) {
      denied?.()
      throw new Error('Access changed')
    }
    const result = await res.json()
    signal.throwIfAborted()
    if (!res.ok) throw new Error(result.error || 'Request failed')
    if (result && typeof result.space === 'string' && result.space !== space) throw new Error('Space mismatch')
    return result
  }
  return {api,request:<T,>(path:string, params:Record<string,string|number>={})=>{
    const query = new URLSearchParams({space})
    for (const [key,value] of Object.entries(params)) query.set(key,String(value))
    return api<T>(path+'?'+query)
  }}
}
