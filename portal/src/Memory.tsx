import {useQuery} from '@tanstack/react-query'
import {FileText} from 'lucide-react'
import {spacesPath, type PanelProps} from './api'

export default function Memory({space,user,request,t}:PanelProps) {
  const notes = useQuery({
    queryKey: ['recent',user.workspace_id,user.sub,space.space],
    queryFn: ({signal}) => request<{items:{id:string; title:string}[]}>(
      spacesPath+'/'+encodeURIComponent(space.space)+'/entries?limit=10', {signal}),
    retry:false, gcTime:0
  })
  if (notes.isError) return <p role="alert">{t('未能加载记忆','Could not load memories')} <button onClick={()=>notes.refetch()}>{t('重试','Retry')}</button></p>
  if (!notes.data) return <p role="status">{t('正在加载…','Loading…')}</p>
  return <section><h2>{t('最近的记忆','Recent memories')}</h2>
    {notes.data.items.length ? <ul>{notes.data.items.map(note=>
      <li key={note.id} className="record"><FileText size={18} aria-hidden/>{note.title}</li>)}</ul>
      : <p className="meta">{t('此空间暂无记忆','No memories in this space')}</p>}
    <a className="legacy" href="/">{t('在原版中搜索和编辑','Search and edit in the classic portal')}</a>
  </section>
}
