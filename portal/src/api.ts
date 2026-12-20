export type User = { sub: string; workspace_id: string; workspace_slug?: string; name?: string }
export type Space = {
  space: string; name: string; kind: 'user' | 'shared'; owner: boolean
  role: 'read' | 'write'; is_default?:boolean; dm_agents?:boolean; note_access?:boolean; agent_invites?: boolean; published_search?: boolean; graph?: boolean; personal_clients?: boolean; personal_writes?: boolean; published_clients?: boolean
}
export type Translate = (zh: string, en: string) => string
export type PanelProps = {
  user: User; space: Space; t: Translate
  request: <T>(path: string, init?: RequestInit) => Promise<T>
}

export const spacesPath = '/coforge/personal-spaces'
export class ApiError extends Error {
  constructor(readonly status: number) { super('HTTP ' + status) }
}
export async function getJSON<T>(path: string, init: RequestInit = {}, user?: User): Promise<T> {
  const url = new URL(path, location.origin)
  if (!path.startsWith('/coforge/') || url.origin !== location.origin ||
      !url.pathname.startsWith('/coforge/')) throw new Error('Unknown MARS route')
  const headers = new Headers(init.headers)
  if (user) {
    headers.set('X-MARS-Workspace', user.workspace_id)
    headers.set('X-MARS-Member', user.sub)
  }
  if (init.body) headers.set('Content-Type', 'application/json')
  const res = await fetch(url, { ...init, headers, credentials: 'same-origin',
    mode: 'same-origin', cache: 'no-store', redirect: 'error' })
  if (!res.ok) throw new ApiError(res.status)
  return await res.json() as T
}
