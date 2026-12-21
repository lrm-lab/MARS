import type {Entry} from './memory-data'

export type Finding = {peer:Entry; kind:'conflict'|'scope'|'check'; rule:string}
type Claim = {subject:string; scope:string; period:string; property:string; value:string; unit:string}

// Parse only a whole, short publication. A search snippet can omit an exception.
function claim(row:Entry):Claim|undefined {
  const body=row.body ?? row.excerpt ?? ''
  if (!body || body.length>=350 || row.needs_review) return
  const context=(row.title+' '+body).normalize('NFKC')
  if (/下周|下月|明年|下个|能否|可否|能不能|吗|如遇|仅当|上月|过期|试行|特例|特殊情况|不适用|之外|以外|条件下|另行|往年|旧版|将于|生效后|是否|改成|例外|除外|除非|临时|特殊|紧急|特批|豁免|仅限于下列|建议|草案|计划|可能|暂定|原先|原为|曾经|改为|此前|已经取消|失效|作废|但|如果|[?？…]|\.\.\./.test(context)) return
  let text=body.normalize('NFKC').trim().replace(/[。.]$/,'')
  const fields=new Map<string,string>()
  const parts=text.split(/[,;，；\n]+/).map(s=>s.trim())
  const rules:string[]=[]
  for (const part of parts) {
    const field=/^(适用范围|范围|对象|时间|生效时间|有效期)\s*:\s*(.+)$/.exec(part)
    if (!field) rules.push(part.replace(/^规则\s*:\s*/, ''))
    else {
      const key=field[1]==='对象'?'object':field[1].includes('范围')?'scope':'time'
      if (fields.has(key)) return
      fields.set(key,field[2])
    }
  }
  if (rules.length!==1) return
  text=rules[0]
  let scope=fields.get('scope') || ''
  if (!scope) {
    const prefix=/^(?:在)?(?:【([^】]+)】|\[([^\]]+)\]|(生产环境|测试环境|预发环境|开发环境|全公司|全组|全员|全国|华[东西南北]区?|[\p{L}\d-]{1,14}(?:团队|部门|分公司|项目组|小组|地区|门店|仓库|仓|站点|分部|园区|厂区|车间)))(?:的|内|:|\s)*/u.exec(text)
    if (prefix) {
      scope=prefix[1]||prefix[2]||prefix[3]
      text=text.slice(prefix[0].length)
    }
  }
  const subject=fields.get('object')||''
  const period=fields.get('time') || ''
  if (row.effective_at && (!Number.isFinite(Date.parse(row.effective_at)) ||
      Date.parse(row.effective_at)>Date.now())) return
  const base={scope,period}
  // Separate a quantified operation from the object. Retain both in the key.
  const operation=/^(.{1,60}?)(最多|最长|至少|最短)([\p{L}]{1,12})\s*(\d{1,9}(?:\.\d{1,3})?)\s*(分钟|小时|天|日|周|年|次|件|份|人|元|公斤|千克)$/u.exec(text)
  if (operation) {
    const [,object,bound,verb,value,unit]=operation
    // Normalize durations, not calendar dates or business days.
    const minutes=unit==='天'?1440:unit==='小时'?60:unit==='分钟'?1:0
    return {...base,subject:(subject+object).trim(),property:bound+verb,
      value:String(Number(value)*(minutes||1)),unit:minutes?'分钟':unit}
  }
  const numeric=/^(.{0,60}?)(上限|限额|下限|额度|标准|截止时间|保留期|保留天数|期限|最长|最多|不得超过|不超过|至少|最低|最高)(?:为|是|:|=)?\s*(\d{1,9}(?:\.\d{1,3})?(?::\d\d)?)\s*(元(?:\/人|\/天|\/晚)?|天|日|小时|分钟|人|次|份|%|GB|MB|点)?$/.exec(text)
  if (numeric) {
    const [,object,key,value,unit]=numeric
    const name=(subject+object).trim()
    if (!name) return
    const property=/^(限额|不得超过|不超过|最多|最高)$/.test(key)?'上限':/^(至少|最低)$/.test(key)?'下限':key
    return {...base,subject:name,property,value:value.includes(':')?value:String(Number(value)),unit:unit||''}
  }
  const permit=/^(.{0,60}?)(禁止|不允许|不得|严禁|允许|可以|必须|无需)(.{1,60})$/.exec(text)
  if (permit) {
    const [,who,verb,what]=permit
    if (/不$|非$|未$/.test(who) || /^(?:不|无需|禁止)/.test(what)) return
    return {...base,subject:(subject+who+'·'+what).trim(),property:/必须|无需/.test(verb)?'义务':'许可',
      value:/^(允许|可以|必须)$/.test(verb)?'yes':'no',unit:''}
  }
}

// Existing authorized MARS pairs are review hints only, never a verdict.
// Never follow a server-supplied URL, or join by title or across revisions.
export function findings(space:string, entries:Entry[], snippets=false) {
  const result=new Map<string,Finding[]>()
  const rows=entries.filter(r=>r.space===space && r.provenance?.space===space && r.provenance.entry===r.id &&
    Number.isSafeInteger(r.provenance.revision) && r.provenance.revision>0)
  const facts=rows.map(row=>snippets?undefined:claim(row))
  function add(a:Entry,b:Entry,kind:Finding['kind'],rule:string) {
    const set=result.get(a.id)??[]
    set.push({peer:b,kind,rule})
    result.set(a.id,set)
  }
  for (let i=0;i<rows.length;i++) for(let j=i+1;j<rows.length;j++){
    const a=rows[i],b=rows[j],x=facts[i],y=facts[j]
    if (a.id===b.id) continue
    const marked=(l:Entry,r:Entry)=>l.conflictsWith?.some(ref=>ref.id===r.id && ref.revision===r.provenance?.revision)
    if (a.effective_at && b.effective_at && Date.parse(a.effective_at)!==Date.parse(b.effective_at)) continue
    if (x && y && x.subject===y.subject && x.property===y.property && x.unit===y.unit) {
      if (x.value===y.value || (x.scope && y.scope && x.scope!==y.scope) ||
          (x.period && y.period && x.period!==y.period)) continue
      const kind=x.scope && y.scope && x.period===y.period && !!a.effective_at===!!b.effective_at?'conflict':'scope'
      const rule=[x.subject,x.property,x.scope===y.scope?x.scope:'',x.period===y.period?x.period:''].filter(Boolean).join(' · ')
      add(a,b,kind,rule);add(b,a,kind,rule)
    } else if (marked(a,b)||marked(b,a)) {
      add(a,b,'check','');add(b,a,'check','')
    }
  }
  return result
}
