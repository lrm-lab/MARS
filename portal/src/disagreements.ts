import type {Entry} from './memory-data'

export type Finding = {peer:Entry; kind:'conflict'|'scope'|'check'; rule:string}
type Claim = {subject:string; scope:string; period:string; property:string; value:string; unit:string}

// Titles can narrow a rule, but ordinary titles need not match. Compare only
// complete, recognized qualifiers. Mixed or partial qualifiers require review.
type Limit = {axis:string; first:number; last:number} | {axis:string; name:string}
function titleLimit(title:string):Limit|undefined {
  const text=title.normalize('NFKC').replace(/\s/g,'').replace(/(?:规定|要求|规则|专用|适用)$/,'')
  const month=/^(?:(\d{4})年)?(0?[1-9]|1[0-2])月$/.exec(text)
  if (month) {
    const id=Number(month[1]??0)*12+Number(month[2])
    return {axis:month[1]?'year-month':'month',first:id,last:id}
  }
  const days=/^(?:周|星期)([一二三四五六日天])(?:[至到~—-](?:周|星期)?([一二三四五六日天]))?$/.exec(text)
  if (days) {
    const index=(d:string)=>'一二三四五六日'.indexOf(d==='天'?'日':d)
    const first=index(days[1]),last=index(days[2]??days[1])
    if (first<=last) return {axis:'weekday',first,last}
  }
  if (/^(管理员|访客|普通用户|普通成员|组长|店长|员工|外包人员|承包商|读者|编辑者)$/.test(text))
    return {axis:'role',name:text}
  const group=/^([\p{L}\d-]+)(客户|门店|分店|分公司|仓库|厂区)$/u.exec(text)
  if (group && !/全体|所有|部分|全部|指定|各|其他|与|和|及|或|仅|限定|[年月周]/.test(text))
    return {axis:group[2],name:text}
  const time=/年|月|季度|周|星期|工作日|节假日|日期|期间|时段|[0-9]日|\d[-/.]\d|班次|白班|夜班/
  const scope=/仅|限于|限定|适用|专用|面向|针对|角色|客户|用户|会员|成员|人员|员工|访客|管理员|门店|分店|分部|分公司|仓库|厂区|区域|地区|团队|部门|【|\[/
  if (time.test(title) || scope.test(title))
    return {axis:'unknown',name:text}
}

function compareLimits(a?:Limit,b?:Limit) {
  if (!a && !b) return 'same'
  if (!a || !b || a.axis!==b.axis || a.axis==='unknown') return 'unclear'
  if ('name' in a && 'name' in b) return a.name===b.name?'same':'apart'
  if ('first' in a && 'first' in b) {
    if (a.last<b.first || b.last<a.first) return 'apart'
    if (a.first===b.first && a.last===b.last) return 'same'
  }
  return 'unclear'
}

// The grammar admits nine integer and three fractional digits. Even days
// converted to thousandths of a minute stay within Number.MAX_SAFE_INTEGER.
function quantity(value:string,unit:string) {
  const minutes=unit==='天'?1440:unit==='小时'?60:unit==='分钟'?1:0
  if (value.includes(':')) return {value,unit}
  if (!minutes) return {value:String(Number(value)),unit}
  const [whole,fraction='']=value.split('.')
  const scaled=Number(whole)*1000+Number(fraction.padEnd(3,'0'))
  return {value:String(scaled*minutes),unit:'分钟'}
}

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
    return {...base,subject:(subject+object).trim(),property:bound+verb,...quantity(value,unit)}
  }
  const numeric=/^(.{0,60}?)(上限|限额|下限|额度|标准|截止时间|保留期|保留天数|期限|最长|最多|不得超过|不超过|至少|最低|最高)(?:为|是|:|=)?\s*(\d{1,9}(?:\.\d{1,3})?(?::\d\d)?)\s*(元(?:\/人|\/天|\/晚)?|天|日|小时|分钟|人|次|份|%|GB|MB|点)?$/.exec(text)
  if (numeric) {
    const [,object,key,value,unit]=numeric
    const name=(subject+object).trim()
    if (!name) return
    const property=/^(限额|不得超过|不超过|最多|最高)$/.test(key)?'上限':/^(至少|最低)$/.test(key)?'下限':key
    return {...base,subject:name,property,...quantity(value,unit||'')}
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
  const limits=rows.map(row=>titleLimit(row.title))
  const once=rows.map(row=>/仅此一次|只此一次|仅限本次|仅本次|仅这一次|限本次|本次特许|一次性例外|仅限一次/.test(row.title+' '+(row.body??row.excerpt??'')))
  function add(a:Entry,b:Entry,kind:Finding['kind'],rule:string) {
    const set=result.get(a.id)??[]
    set.push({peer:b,kind,rule})
    result.set(a.id,set)
  }
  for (let i=0;i<rows.length;i++) for(let j=i+1;j<rows.length;j++){
    const a=rows[i],b=rows[j],x=facts[i],y=facts[j]
    if (a.id===b.id || once[i] || once[j]) continue
    const limit=compareLimits(limits[i],limits[j])
    if (limit==='apart') continue
    const marked=(l:Entry,r:Entry)=>l.conflictsWith?.some(ref=>ref.id===r.id && ref.revision===r.provenance?.revision)
    if (a.effective_at && b.effective_at && Date.parse(a.effective_at)!==Date.parse(b.effective_at)) continue
    if (x && y && x.subject===y.subject && x.property===y.property && x.unit===y.unit) {
      if (x.value===y.value || (x.scope && y.scope && x.scope!==y.scope) ||
          (x.period && y.period && x.period!==y.period)) continue
      const kind=limit==='same' && x.scope && y.scope && x.period===y.period && !!a.effective_at===!!b.effective_at?'conflict':'scope'
      const rule=[x.subject,x.property,x.scope===y.scope?x.scope:'',x.period===y.period?x.period:''].filter(Boolean).join(' · ')
      add(a,b,kind,rule);add(b,a,kind,rule)
    } else if (marked(a,b)||marked(b,a)) {
      add(a,b,'check','');add(b,a,'check','')
    }
  }
  return result
}
