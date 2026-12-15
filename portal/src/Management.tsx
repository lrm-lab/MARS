import type { PanelProps } from './api'

export default function Management({t,space,page}:PanelProps & {page:'access'|'clients'}) {
  if (space.kind !== 'shared') return <p>{t('此空间仅当前账号可访问。','This space is private to your account.')}</p>
  if (page === 'access' && !space.owner) return <p>{t('仅空间所有者可管理授权。','Only the space owner can manage access.')}</p>
  return <a href="/" className="legacy">{t('在原版中管理','Manage in the classic portal')}</a>
}
