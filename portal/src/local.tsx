import {createRoot, type Root} from 'react-dom/client'
import {lazy,Suspense,type ComponentType} from 'react'
import {localRequests,type LocalProps} from './local-api'
import './local.css'

const modules = import.meta.glob<{default:ComponentType<LocalProps>}>('./Local*.tsx')
const panels = new Map<string,ComponentType<LocalProps>>()
for (const [key,name] of [['graph','LocalGraph'],['memories','LocalMemories']]) {
  const load = modules['./'+name+'.tsx']
  if (load) panels.set(key,lazy(load))
}
let root:Root|undefined
let scope:AbortController|undefined
let current = ''
type Route = Pick<LocalProps,'space'|'models'|'selected'|'open'> & {view:string}
function mount({view,space,selected,models,open}: Route) {
  scope?.abort()
  const Panel = panels.get(view)
  const key = JSON.stringify([space,view])
  if (current!==key || !Panel) {
    root?.unmount()
    root = undefined
  }
  current = key
  const back = document.querySelector<HTMLAnchorElement>('#classic')!
  back.href = '/?space='+encodeURIComponent(space)+location.hash.replace(/^#\//,'#')
  if (!Panel) return false
  const content = document.querySelector<HTMLElement>('#content')!
  if (!root) {
    content.replaceChildren()
    root = createRoot(content)
  }
  scope = new AbortController()
  const active = scope.signal
  const denied = ()=>{
    if (active.aborted) return
    scope?.abort()
    root?.render(<p role="alert">{navigator.language.startsWith('en')
      ? 'Access changed. Reload to verify.' : '访问权限已变化，请重新加载。'}</p>)
  }
  const props:LocalProps = {space,selected,models,...localRequests(space,active,denied),
    open:(page,id)=>{if (!active.aborted) open(page,id)},
    t:(cn,en)=>navigator.language.startsWith('en')?en:cn}
  root.render(<Suspense fallback={<p role="status">…</p>}><Panel {...props}/></Suspense>)
  return true
}
Object.assign(window,{marsLocalPanel:mount})
