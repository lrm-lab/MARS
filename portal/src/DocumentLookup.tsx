import {BookMarked, ChevronRight, FileText, Search} from 'lucide-react'
import type {Translate} from './api'
import type {Evidence, Target, View} from './documents-data'

type Props={t:Translate; result?:Evidence; input:string; edit:(value:string)=>void
  search:(q:string)=>void; open:(view:View)=>void}

export default function DocumentLookup({t,result,input,edit,search,open}:Props) {
  return <>
    <h2 tabIndex={-1}>{t('联查资料与记忆','Search documents and memories')}</h2>
    <p className="doc-meta">{t('只查当前空间已保存的正文。匹配片段供核对，缺少条件时无法判断条款是否适用。',
      'Only saved text in this space is searched. Check the excerpts and any missing conditions before applying a clause.')}</p>
    <form role="search" className="doc-find" onSubmit={e=>{e.preventDefault();if(input.trim())search(input.trim())}}>
      <label><Search size={18}/><input type="search" required maxLength={160} value={input}
        aria-label={t('问题或关键词','Question or keywords')} onChange={e=>edit(e.target.value)}
        placeholder={t('输入问题或关键词','Ask a question or enter keywords')}/></label>
      <button disabled={!input.trim()}>{t('联查','Search')}</button>
    </form>
    {result && (['memories','documents'] as const).map(kind=>{
      const memory=kind==='memories'
      const {items,limited}=result[kind]
      return <section key={kind} className="evidence">
        <h3>{memory?t('私人记忆','Private memories'):t('资料正文','Document text')} · {items.length}</h3>
        {!items.length && <p>{memory?t('未找到匹配的记忆。','No matching memory found.'):t('未找到匹配的资料。','No matching document found.')}</p>}
        {limited && <p role="status">{t('已达检索或展示上限，结果可能不全。','Search or display limit reached. Results may be incomplete.')}</p>}
        {items.map(r=>{
          const target:Target={id:r.id,version:r.version,paragraph:r.paragraph}
          return <button className="doc-row" key={r.id} data-return={kind+r.id}
            onClick={()=>open(memory?{kind:'passage',note:target}:{kind:'read',target})}>
            {memory?<BookMarked size={19}/>:<FileText size={19}/>}
            <span><strong>{r.title}</strong>
              <small>{r.related?t('由记忆关联，待核实','Related via memory · verify'):
                t('问题关键词匹配','Question keyword match')}</small>
              <span>{r.excerpt}</span>
              <small>{r.page?t('PDF 提取文本 · 第 '+r.page+' 页','PDF text · Page '+r.page):
                t('第 '+r.paragraph+' 段','Paragraph '+r.paragraph)} · v{r.version} · {r.id.slice(0,8)}</small>
            </span><ChevronRight size={16}/>
          </button>
        })}
      </section>
    })}
  </>
}
