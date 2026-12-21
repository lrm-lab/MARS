import {useState} from 'react'
import {Link} from 'react-router'
import {AlertTriangle, FilePenLine} from 'lucide-react'
import type {Translate} from './api'
import type {Entry} from './memory-data'
import type {Finding} from './disagreements'
import {uuid} from './launch'
import {localInstant} from './localInstant'
import './publication-review.css'

export function warning(entry:Entry, matches:Finding[]|undefined, t:Translate) {
  if (entry.needs_review) return (entry.review_depth??0)>1
    ? t('间接依据变化','Indirect evidence changed'):t('引用依据变化','Evidence changed')
  if (matches?.some(m=>m.kind==='conflict')) return t('规则有分歧','Rules disagree')
  if (matches?.some(m=>m.kind==='scope')) return t('范围或时间待核','Verify scope or time')
  if (matches?.length) return t('分歧待核','Check evidence')
}

const valid=(n?:number)=>Number.isSafeInteger(n) && n!>0
function Source({id,rev,title}:{id:string;rev:number;title?:string}) {
  if (!uuid.test(id) || !valid(rev)) return null
  return <Link to={{search:'?entry='+id+'&revision='+rev}}>{title} · {id.slice(0,8)} · v{rev} ↗</Link>
}

export function PublicationReview({row,entries,matches=[],t}:{
  row:Entry; entries:Entry[]; matches?:Finding[]; t:Translate
}) {
  const [draft,edit]=useState<string>()
  const refs=row.references??[]
  const label=warning(row,matches,t)
  const version=row.provenance!.revision
  if (!label && !refs.length && !row.change_kind) return null
  return <section className="pub-review">
    {row.change_kind && <p><strong>{row.change_kind==='correction'?t('当时记录有误','Correction'):t('后来发生变化','Later change')}</strong>
      {row.effective_at && <> · {t('生效','Effective')} {localInstant(row.effective_at,t)}</>}</p>}
    {row.needs_review && <div className="pub-alert" role="status">
      <strong><AlertTriangle size={16}/>{label} · {row.review_depth} {t('层','hops')}</strong>
      <p>{t('请沿出处核对现行依据。其他依据仍可独立成立，结论未自动更改。','Trace the current sources. Independent evidence can still hold. The conclusion is unchanged.')}</p>
    </div>}
    {!!refs.length && <><h3>{t('引用依据','Cited publications')}</h3>
      {refs.map(r=>{
        const rev=r.status==='current'?r.revision:r.current_revision
        const peer=entries.find(item=>item.id===r.entry && item.provenance?.revision===rev)
        return <div key={r.entry} className="pub-source">
          <span>{r.entry.slice(0,8)} · v{r.revision} · {r.status==='withdrawn'?t('已撤回','Withdrawn'):
            r.status==='changed'?t('已换版','Superseded'):peer?.needs_review?t('依据待核','Review needed'):t('版本一致','Same version')}</span>
          {r.status!=='withdrawn' && valid(rev) && <Source id={r.entry} rev={rev!} title={peer?.title||t('核对当前出处','Check current source')}/>}
        </div>
      })}</>}
    {matches.map(({kind,peer,rule})=><div key={peer.id} className="pub-alert">
      <strong>{kind==='conflict'?t('同范围规则有分歧','Rules disagree in this scope'):
        kind==='scope'?t('范围或时间待核，不能确定冲突','Scope or time unclear. Check before comparing.'):
        t('已有分歧线索，请核对两方','Review an existing disagreement')}</strong>
      {rule && <p>{rule}</p>}
      {[row,peer].map(item=><div key={item.id} className="pub-source">
        <Source id={item.id} rev={item.provenance!.revision} title={item.title}/>
        <span>{item.body??item.excerpt}</span>
      </div>)}
    </div>)}
    {label && (draft===undefined?<button onClick={()=>edit(t('请核对','Please check')+' '+row.title+' · '+row.id+' · v'+version+'。'+
      t('适用范围、时间与更正建议待补充。','Add scope, dates and a proposed correction.'))}>
      <FilePenLine size={16}/>{t('起草更正建议','Draft correction')}</button>:
      <div className="pub-draft"><label>{t('更正建议','Correction draft')}
        <textarea rows={4} maxLength={4000} value={draft} onChange={e=>edit(e.target.value)}/></label>
        <small>{t('仅在当前页面编辑，不保存或发送。请通过原沟通渠道核实，由发布人预览确认。','Local draft only. Nothing is saved or sent. Verify with the publisher before confirmation.')}</small>
        <button onClick={()=>edit(undefined)}>{t('清除草稿','Discard draft')}</button></div>)}
  </section>
}
