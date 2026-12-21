import type { Translate } from './api'

// Some localized patterns put the offset immediately before the hour.
// Keep the offset for this instant (including DST), but separate it visibly.
export function localInstant(iso:string,t:Translate) {
  const value=new Date(iso)
  const locale=t('zh-CN','en-US')
  const date=value.toLocaleDateString(locale)
  const time=value.toLocaleTimeString(locale,{hourCycle:'h23',hour:'2-digit',minute:'2-digit',second:'2-digit'})
  const offset=new Intl.DateTimeFormat(locale,{timeZoneName:'shortOffset'})
    .formatToParts(value).find(part=>part.type==='timeZoneName')?.value
  return [date,time,offset].filter(Boolean).join(' · ')
}

// The graph and overview APIs expose updated_at as effective_at. Publication
// declarations use the same field name for a separate, user-supplied instant.
export const versionRecorded = (t:Translate) => t('本版记录时间','Version recorded')
