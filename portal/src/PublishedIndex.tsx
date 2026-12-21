import {versionRecorded} from './localInstant'
import {useEffect,useLayoutEffect,useRef,useState} from 'react'
import {Link,useLocation,useNavigate} from 'react-router'
import {ArrowLeft,ArrowUpRight,BookOpen,CalendarDays,ChevronRight,Folder,Network,RefreshCw,Search} from 'lucide-react'
import {checkOverview,parseEntry,readIndex,type Axis,type IndexProps,type Publication,type Snapshot} from './publicationIndex'
import * as GraphPanel from './HostedGraph'
import * as MemoryPanel from './Memory'
import {useReturnPosition} from './ReturnPosition'
import './published-index.css'

const destinations = {
  graph: Reflect.get(GraphPanel,'supportsEntry')===true,
  memory: Reflect.get(MemoryPanel,'supportsEntry')===true,
  timeline:true, library:true
}

export type {IndexProps} from './publicationIndex'
type Props=IndexProps & {library:boolean}
type ListPosition={id:string;revision:number;y:number;listKey:string}
type ReturnPoint=ListPosition & {axis:Axis;day:string;filter:string;term:string;pages:number}
const dayKey=(stamp:string|null)=>{
  if(!stamp) return ''
  const d=new Date(stamp)
  return [d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-')
}
const query=(r:Publication)=>'?entry='+r.id+'&revision='+r.revision

export default function PublishedIndex(props:Props) {
  const {space,user,t,library}=props
  const base='/w/'+encodeURIComponent(user.workspace_id)+'/'+encodeURIComponent(space.space)+'/'
  if(space.kind!=='shared' || !space.graph) return <section className="pub-index">
    <p role="alert">{t('此空间未提供小组图谱。','Group graph unavailable in this space.')}</p>
    <Link to={base+'memory'}>{t('返回记忆','Back to memory')}</Link>
  </section>
  return <Browser key={JSON.stringify([user.workspace_id,user.sub,space.space,library])} {...props} base={base}/>
}

function Browser(props:Props & {base:string}) {
  const {library,t,base,request,space}=props
  const {search,pathname,key:entryKey}=useLocation()
  const positions=useReturnPosition()
  const slot='published:'+pathname+':'+entryKey
  const selected=parseEntry(search)
  const [saved]=useState(()=>{
    const point=positions.get(slot) as ReturnPoint|undefined
    return point && selected?.id===point.id && selected.revision===point.revision ? point : undefined
  })
  useLayoutEffect(()=>{positions.delete(slot)},[positions,slot])
  const navigate=useNavigate()
  const [axis,setAxis]=useState<Axis>(saved?.axis??'recorded')
  const [day,setDay]=useState(saved?.day??'')
  const [filter,setFilter]=useState(saved?.filter??'')
  const [term,setTerm]=useState(saved?.term??'')
  const [pages,setPages]=useState(saved?.pages??5)
  const [tick,reload]=useState(0)
  const [state,setState]=useState<{key:string;data?:Snapshot}>()
  const key=JSON.stringify([axis,day,pages,search,tick])
  const back=useRef<ListPosition|null>(saved??null)
  const reading=useRef<{key:string;y:number}|null>(null)
  function forget() {
    back.current=null
    reading.current=null
    continuation.current=null
    setFilter('');setTerm('');setPages(5);setAxis('recorded');setDay('')
  }
  const continuation=useRef<{snapshot:Snapshot;y:number;count:number}|null>(null)
  const heading=useRef<HTMLHeadingElement>(null)
  const zh=t('中','en')==='中'
  const format=(stamp:string|null)=>stamp ? new Date(stamp).toLocaleString(zh?'zh-CN':'en-US',
    {dateStyle:'medium',timeStyle:'short'}) : t('未确认','Unconfirmed')
  const invalid=!!search && !selected
  const current=state?.key===key?state:undefined
  const data=current?.data
  useEffect(()=>{
    const prior=continuation.current?.snapshot
    const origin=back.current
    const target=parseEntry(search)
    if(origin && (search ? target?.id!==origin.id || target.revision!==origin.revision : entryKey!==origin.listKey)) {
      forget()
    }
    let active:AbortController|undefined
    async function load(clear=false, resume?:Snapshot) {
      active?.abort()
      const controller=active=new AbortController()
      if(clear) {
        // Hide content during the permission check, but keep the pre-collapse
        // position across rapid focus events until this exact version returns.
        if(target && document.querySelector('.pub-index .pub-detail'))
          reading.current={key,y:window.scrollY}
        setState(undefined)
      }
      const signal=AbortSignal.any([controller.signal,AbortSignal.timeout(15000)])
      try {
        if(invalid) {
          // A malformed route still has a group header. Verify access without requesting any detail.
          await checkOverview(props,signal)
          return
        }
        const result=await readIndex(props,signal,axis,day,pages,parseEntry(search),resume)
        signal.throwIfAborted()
        const previous=back.current
        if(result.stale || (previous && !result.rows.some(row=>
            row.id===previous.id && row.revision===previous.revision))) forget()
        setState({key,data:result})
      } catch {
        if(!controller.signal.aborted) {forget();setState({key})}
      }
    }
    void load(false,prior)
    const check=()=>void load(true)
    const offline=()=>{active?.abort();forget();setState({key})}
    window.addEventListener('offline',offline)
    const timer=setInterval(()=>void load(),30000)
    window.addEventListener('focus',check)
    return ()=>{active?.abort();clearInterval(timer); window.removeEventListener('offline',offline);window.removeEventListener('focus',check)}
  },[key,request,invalid,entryKey])

  const ready=!!current
  useLayoutEffect(()=>{
    if(!ready) return
    const pending=continuation.current
    continuation.current=null
    if(pending && !search && data) {
      const rows=document.querySelectorAll<HTMLElement>('.pub-index .pub-row')
      const focus=rows[pending.count] ?? document.querySelector<HTMLElement>('.pub-more') ?? rows[rows.length-1]
      focus?.focus({preventScroll:true})
      window.scrollTo(0,pending.y)
      return
    }
    const position=reading.current
    reading.current=null
    if(search && position?.key===key && data?.body!==undefined && !data.stale) {
      window.scrollTo(0,position.y)
    } else if(search) {
      heading.current?.focus({preventScroll:true})
      window.scrollTo(0,0)
    } else if(back.current) {
      const {id,y}=back.current
      document.getElementById('pub-'+id)?.focus({preventScroll:true})
      window.scrollTo(0,y)
      back.current=null
    }
  },[ready,search,key])
  const exit=<button onClick={()=>back.current ? navigate(-1) : navigate(pathname,{replace:true})}><ArrowLeft size={17}/>{t('返回列表','Back to list')}</button>
  const retry=<button onClick={()=>reload(x=>x+1)}><RefreshCw size={15}/>{t('刷新','Refresh')}</button>
  if(invalid || (current && !data)) return <section className="pub-index">
    <p role="alert">{invalid?t('记录链接无效。','Invalid publication link.'):t('无法核对当前发布或访问权限。','Cannot verify publications or access.')}</p>
    {search && exit}{!invalid && retry}</section>
  if(!data) return <p role="status">{t('正在核对小组发布…','Checking publications…')}</p>
  const more=data.more && <button className="pub-more" onClick={()=>{
    continuation.current={snapshot:data,y:window.scrollY,count:document.querySelectorAll('.pub-index .pub-row').length}
    setPages(Math.max(pages,(data.next??0)/8)+5)
  }}>
    {t('继续加载已发布记录','Load more publications')}</button>
  const record=data.rows.find(r=>r.id===selected?.id && r.revision===selected.revision)
  const times=(r:Publication)=><dl className="pub-times">
    <div><dt>{t('发生','Event')}</dt><dd>{format(r.event_time)}</dd></div>
    <div><dt>{t('首次录入','First recorded')}</dt><dd>{format(r.recorded_at)}</dd></div>
    <div><dt>{versionRecorded(t)}</dt><dd>{format(r.effective_at)}</dd></div>
  </dl>
  if(selected) return <section className="pub-index">
    <div className="pub-top">{exit}{retry}</div>
    {data.stale || !record ? <div role="alert"><h2 ref={heading} tabIndex={-1}>
      {data.more && !data.rows.some(r=>r.id===selected.id)
        ? t('尚未找到该记录，仍有页面未加载。','Not found yet. More pages are available.')
        : t('当前范围内找不到这个版本。','Version unavailable in this range.')}</h2>{more}</div> :
    <article className="pub-detail">
      <div><small>{t('小组发布','Group publication')} · v{record.revision}</small>
        <h2 ref={heading} tabIndex={-1}>{record.title}</h2>
        <p className="pub-body">{data.body}</p>
        <p className="pub-id">{t('共享 ID','Shared ID')} · {record.id}</p>
        {times(record)}
      </div>
      <div className="pub-related">
        <h3>{t('关联证据','Related evidence')}</h3>
        {[...record.relations].map(rel=><p key={rel}>{rel}</p>)}
        {!record.relations.size && <p>{t('已加载部分没有关联。','No relations loaded.')}</p>}
        {data.more && <small>{t('仅显示已加载的关系。','Loaded relations only.')}</small>}
        {(['memory','graph',library?'timeline':'library'] as const).map(page=>
          <Link key={page} onClick={event=>{
            if(event.button!==0 || event.altKey || event.metaKey || event.ctrlKey || event.shiftKey) return
            const origin=back.current
            if(origin && origin.id===record.id && origin.revision===record.revision) {
              positions.set(slot,{...origin,axis,day,filter,term,pages} satisfies ReturnPoint)
            }
          }} to={base+page+(destinations[page]?query(record):'')}>
            {page==='memory'?<BookOpen/>:page==='graph'?<Network/>:library?<CalendarDays/>:<Folder/>}
            {page==='memory'?(destinations.memory?t('记忆来源','Memory source'):t('小组记忆','Group memories')):
              page==='graph'?(destinations.graph?t('图上关系','Graph'):t('小组图谱','Group graph')):library?t('时间线','Timeline'):t('小组资料库','Group library')}
            <ArrowUpRight/></Link>)}
      </div>
    </article>}
  </section>

  const clock=(r:Publication)=>axis==='event'?r.event_time:r.recorded_at
  const bucket=(r:Publication)=>dayKey(clock(r)) || 'unknown'
  const folders=new Map<string,{name:string;count:number}>()
  const rows=data.rows.filter(r=>[r.title,...r.relations,...r.entities.values()].join(' ').toLowerCase().includes(term.trim().toLowerCase()))
  for(const r of rows) {
    const entries=library?(r.entities.size?r.entities:new Map([['none',t('未关联实体','No entity')]])):
      new Map([[bucket(r),dayKey(clock(r)) || t('发生日未确认','Unconfirmed date')]])
    for(const [id,name] of entries) folders.set(id,{name,count:(folders.get(id)?.count??0)+1})
  }
  const activeFilter=folders.has(filter)?filter:''
  const shown=rows.filter(r=>!activeFilter || (library?(activeFilter==='none'?!r.entities.size:r.entities.has(activeFilter)):bucket(r)===activeFilter))
  const menu=[...folders.entries()]
  if(library) menu.sort((a,b)=>b[1].count-a[1].count || a[1].name.localeCompare(b[1].name))
  const label=library?t('实体目录','Entities'):t('日期索引','Dates')
  const all=t('全部','All')
  return <section className="pub-index">
    <div className="pub-top"><p>{library?t('小组发布索引 · 仅含当前版本，不含个人文件或聊天。','Current group publications only. No personal files or chats.'):
      axis==='event'?t('按确认的发生日筛当前版，含补录。设截止日后排除未确认日期。','Current versions by confirmed event, including late additions. Cutoff excludes undated items.'):
      t('按首次录入排列。截止日后更正的记录会被排除，不回放旧版。','First recorded order. Later edits are excluded at cutoff. No historical replay.')}</p>{retry}</div>
    <div className="pub-tools">
      <label><Search size={17}/><input type="search" placeholder={t('筛选已加载的标题、实体或关系','Filter loaded titles, entities or relations')}
        aria-label={t('筛选已加载内容','Filter loaded results')} value={term} onChange={e=>{setTerm(e.target.value);setFilter('')}}/></label>
      {!library && <>
        <div className="pub-switch">{(['recorded','event'] as const).map(a=><button key={a} aria-pressed={axis===a}
          onClick={()=>{setAxis(a);setFilter('');setPages(5)}}>{a==='event'?t('发生时间','Event'):t('录入时间','Recorded')}</button>)}</div>
        <label>{t('截至','Through')}<input type="date" value={day} onChange={e=>{setDay(e.target.value);setFilter('');setPages(5)}}/></label>
        {day && <button onClick={()=>{setDay('');setFilter('')}}>{t('清除日期','Clear date')}</button>}
      </>}
    </div>
    <div className="pub-scope" role="status">{t('已加载','Loaded')} {data.rows.length} · {t('匹配','Matching')} {shown.length}
      {(data.more||data.limited) && <strong> · {t('仅统计已加载部分','Loaded scope only')}</strong>}
      {!library && <span>{Intl.DateTimeFormat().resolvedOptions().timeZone}</span>}</div>
    <div className="pub-grid">
      <div className="pub-directory">
        <h2>{label}</h2>
        <select aria-label={label} value={activeFilter} onChange={e=>setFilter(e.target.value)}>
          <option value="">{all} ({rows.length})</option>
          {menu.map(([id,item])=><option key={id} value={id}>{item.name} ({item.count})</option>)}
        </select>
        <div>{[['',{name:all,count:rows.length}] as const,...menu].map(([id,item])=>
          <button key={id} aria-pressed={activeFilter===id} onClick={()=>setFilter(id)}>
            {library?<Folder size={16}/>:<CalendarDays size={16}/>}<span>{item.name}</span><b>{item.count}</b>
          </button>)}</div>
      </div>
      <div className="pub-feed">
        {!shown.length && <p className="pub-empty">{t('当前范围内没有匹配的发布。','No matching publications in this range.')}</p>}
        {shown.map((r,i)=><div key={r.id}>
          {!library && (!i || bucket(shown[i-1])!==bucket(r)) && <h3>{dayKey(clock(r)) || t('发生日未确认','Unconfirmed date')}</h3>}
          <button id={'pub-'+r.id} className="pub-row" onClick={()=>{
            back.current={id:r.id,revision:r.revision,y:window.scrollY,listKey:entryKey}
            navigate(pathname+query(r))
          }}>
            <span><strong>{r.title}</strong><small>v{r.revision} · {r.id.slice(0,8)}</small></span>
            {r.relations.size>0 && <span className="pub-rel">{[...r.relations][0]}{r.relations.size>1?' +'+(r.relations.size-1):''}</span>}
            <span className="pub-stamp">{t('小组发布','Group publication')} · {versionRecorded(t)} {format(r.effective_at)}</span>
            <ChevronRight size={18}/>
          </button>
        </div>)}
        {more}
      </div>
    </div>
  </section>
}
