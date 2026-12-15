import {useEffect,useRef,useState} from 'react'
import {History, Pin} from 'lucide-react'
import {Inspector,RecordView,type RecordData} from './LocalGraph'
import {timeLabel,useRead} from './Timeline'
import type {LocalProps} from './local-api'
import './records.css'

type Page = {items:(Omit<RecordData,'body'> & {excerpt:string})[];next_offset:number|null}
type Version = {entry:string;revision:number;change_time:string;snapshot:RecordData}
const forms = ()=> (window as typeof window & {marsMemoryForms:{
  recordActions:(item:RecordData)=>HTMLElement
  appendRelations:(node:HTMLElement,item:RecordData)=>void
  entryEditor:(item:RecordData)=>void
}}).marsMemoryForms

function Versions({item,ctx}:{item:RecordData;ctx:LocalProps}) {
  const {t,request,space} = ctx
  const {data,failed,retry}=useRead(JSON.stringify([space,item.id,item.updated_at]),async()=>{
    const versions=await request<Version[]>('entries/'+encodeURIComponent(item.id)+'/versions')
    return versions.filter(v=>v.entry===item.id && v.snapshot.id===item.id &&
      v.snapshot.space===space && v.snapshot.collection==='memories')
  },request)
  if (failed) return <button onClick={retry}>{t('重试读取版本','Retry loading history')}</button>
  if (!data) return <p role="status">{t('正在核对版本…','Loading history…')}</p>
  if (!data.length) return <p>{t('当前空间没有可用的历史版本。','No previous versions in this space.')}</p>
  return <section className="lm-history">
    <p>{t('采用旧版会打开编辑器。保存后更新标题、正文、标签和类型，保留当前来源、置顶和发生时间。','Review before saving. Only the title, body, tags and type are copied. The source, pin and event date stay unchanged.')}</p>
    {data.map(({revision,change_time,snapshot})=><details key={revision}>
      <summary>v{revision} · {timeLabel(change_time)} · {snapshot.title}</summary>
      <div className="lm-compare">
        {[item,snapshot].map((r,i)=><section key={i}>
          <small>{i?'v'+revision:t('当前内容','Current')}</small>
          <h3>{r.title}</h3><small>{[r.kind,...r.tags].join(' · ')}</small>
          <p className="kg-body">{r.body}</p>
        </section>)}
      </div>
      <button onClick={()=>forms().entryEditor({...item,title:snapshot.title,body:snapshot.body,
        tags:snapshot.tags,kind:snapshot.kind})}>{t('采用这个版本的内容','Use this version')}</button>
    </details>)}
  </section>
}

function Actions({item,ctx}:{item:RecordData;ctx:LocalProps}) {
  const ref=useRef<HTMLDivElement>(null)
  const [history,toggle]=useState(false)
  const {t}=ctx
  useEffect(()=>{
    const host=ref.current!
    host.replaceChildren(forms().recordActions(item))
    forms().appendRelations(host,item)
    return ()=>host.replaceChildren()
  },[item])
  return <>
    <div ref={ref}/>
    <button className="lm-toggle" aria-expanded={history} onClick={()=>toggle(!history)}>
      <History size={16}/>{t('查看版本','View history')}
    </button>
    {history && <Versions item={item} ctx={ctx}/>}
  </>
}

export default function LocalMemories(ctx:LocalProps) {
  return <Memories key={ctx.space} {...ctx}/>
}

function Memories(ctx:LocalProps) {
  const {space,selected,t,request,open}=ctx
  const [input,setInput]=useState('')
  const [filter,setFilter]=useState({q:'',offset:0})
  const [epoch,bump]=useState(0)
  const [source,setSource]=useState<{id:string;message?:string;from:string}>()
  const changed=()=>bump(n=>n+1)
  const inspect=(id:string,message?:string)=>setSource({id,message,from:selected})
  const {data,failed,retry}=useRead(JSON.stringify([space,filter,epoch]),async()=>{
    const result=await request<Page>('search',{collection:'memories',...filter,mode:'basic',limit:40})
    if (result.items.some(row=>row.space!==space || row.collection!=='memories')) throw Error()
    return result
  },request)
  useEffect(()=>setSource(undefined),[selected])
  return <div className={'kg lm'+(selected?' lm-open':'')}>
    <section className="lm-list">
      <h2>{t('长期记忆','Memories')}</h2>
      <form className="kg-tools" onSubmit={e=>{e.preventDefault();setFilter({q:input.trim(),offset:0});if(selected)open('memories')}}>
        <input aria-label={t('筛选长期记忆','Filter memories')} placeholder={t('标题、正文或标签','Title, body or tag')}
          maxLength={400} value={input} onChange={e=>setInput(e.target.value)}/>
        <button>{t('筛选','Filter')}</button>
      </form>
      {failed ? <button onClick={retry}>{t('重新加载','Reload')}</button> : !data ? <p role="status">…</p> : <>
        {!data.items.length && <p>{t('没有匹配的记忆。','No matching memories.')}</p>}
        {data.items.map(row=><button key={row.id} aria-pressed={row.id===selected} onClick={()=>open('memories',row.id)}>
          <b>{row.pinned && <Pin size={14}/>} {row.title}</b>
          <small>{row.kind} · {timeLabel(row.updated_at)}</small>
          <span>{row.excerpt?.slice(0,120)}</span>
        </button>)}
        <div className="kg-tools">
          {filter.offset>0 && <button onClick={()=>setFilter({...filter,offset:Math.max(filter.offset-40,0)})}>{t('上一页','Previous')}</button>}
          {data.next_offset!=null && <button onClick={()=>setFilter({...filter,offset:data.next_offset!})}>{t('下一页','Next')}</button>}
        </div>
      </>}
    </section>
    {selected && <section className="lm-detail" aria-label={t('记录详情','Record details')}>
      <button onClick={()=>open('memories')}>{t('返回列表','Back to list')}</button>
      <RecordView key={selected} ctx={ctx} target={{id:selected}} changed={changed} epoch={epoch} inspect={inspect}
        extra={item=><Actions key={item.updated_at} item={item} ctx={ctx}/>}/>
    </section>}
    {source && source.from===selected && <Inspector start={source} ctx={ctx} changed={changed} epoch={epoch} close={()=>setSource(undefined)}/>}
  </div>
}
