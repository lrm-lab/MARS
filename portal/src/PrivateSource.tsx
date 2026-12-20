import {TeamSource} from './TeamSource'
import {Link} from 'react-router'
import {ArrowLeft, CirclePause, HardDrive, ShieldQuestion} from 'lucide-react'
import type {Translate,User} from './api'
import './private-source.css'

export function PrivateSource({user,t,teamSources}:{user:User;t:Translate;teamSources?:boolean}) {
  return <main className="private-source">
    <Link className="legacy" to="/"><ArrowLeft size={16}/>{t('返回空间','Back to spaces')}</Link>
    <p className="meta">{user.name || user.sub} · {user.workspace_id}</p>
    <h1>{t('Agent 私有记忆','Agent private memory')}</h1>
    <p>{t('私有和团队记忆分别默认用 CoForge 原生。保存设置后还需宿主确认生效。安装 App、加入小组或更换团队来源都不会迁移私库。',
      'Both sources default to CoForge native. Saving a preference requires separate confirmation from the host. Installing an App, joining a group or changing team settings does not move private notes.')}</p>
    <section className="private-status" role="status">
      <ShieldQuestion size={22} aria-hidden/>
      <div><h2>{teamSources?t('私库尚未验证','Private source unverified'):t('尚未验证所有权','Ownership not verified')}</h2>
        <p>{teamSources?t('私库迁移需要单独确认归属和停写。','Private migration requires separate ownership and write-pause checks.'):t('此处无法核实你可管理的 Agent，也无法确认宿主已停写。当前来源未知。网页不会读取私库或执行切换。',
          'This page cannot verify ownership or confirm that host writes have stopped. The current source is unknown. Private records and switching are unavailable here.')}</p></div>
    </section>
    <div className="source-choices">
      <section>
        <h2>{t('私有记忆来源','Private source')}</h2>
        <p>{t('CoForge 原生私库 ↔ MARS 私库','CoForge native ↔ MARS private')}</p>
        <p>{t('已选来源未知 · 宿主生效来源未知','Selection unknown · Active source unknown')}</p>
        <p className="meta">{t('此页未接管私库读写。迁入或迁回只影响指定 Agent 的个人记录，需要所有者核对和停写。','This page does not control private reads or writes. Moving the selected Agent’s records requires verified ownership and paused writers.')}</p>
      </section>
      <section>
        <h2>{t('团队记忆来源','Team source')}</h2>
        <p>{t('CoForge 原生团队记忆 ↔ MARS 小组','CoForge native ↔ MARS group')}</p>
        {teamSources ? <TeamSource user={user} t={t}/> : <p>{t('已选来源未知 · 宿主生效来源未知','Selection unknown · Active source unknown')}</p>}
        <p className="meta">{t('独立于私库。MARS 仅读取获准小组的已发布结论。还需核对 Agent 及小组授权。','Independent of private storage. MARS reads only published conclusions in an authorized group. Agent and group grants must be verified.')}</p>
      </section>
    </div>
    <section>
      <h2><HardDrive size={20} aria-hidden/>{t('在 Agent 所在电脑核对','Check on the Agent’s computer')}</h2>
      <p>{t('仅限独占 Linux 账户的本机所有者。在安装了所有者工具的 MARS 目录执行，先查看配置说明。',
        'For a dedicated Linux account only. In the local MARS installation with the owner tools, review the configuration first.')}</p>
      <code>python3 -m ledger.owner_console --help</code>
      <p>{t('私库切换前请核对需重启的 Agent。停写期间记忆暂停使用。等待重启时请保留备份，启动失败请核对宿主后重试。以宿主回执确认生效。团队记忆独立核对。',
        'Check which Agent needs to restart before switching. While paused or awaiting restart, keep the backup. If startup fails, check the host and retry. Verify each active source with the host.')}</p>
      <ol>
        <li>{t('按 PRIVATE_OWNER.md 准备本机配置。先核对工作区、Agent 和旧版切换状态，再查看当前来源和配置版本。',
          'Follow PRIVATE_OWNER.md to prepare the local profile. Verify the workspace, Agent and previous transition before checking the source and revision.')}</li>
        <li>{t('迁入前保留原库备份，停止写入并核实队列已排空。先暂存副本，再核对私库、记录和版本，确认后切换。',
          'Back up the original data, stop writers and verify the queue has drained. Stage the copy and verify its destination and revisions before confirming.')}</li>
        <li>{t('迁回前再次停写，核对冻结副本。恢复完成后检查备份和版本，再按宿主流程启动。',
          'Before returning to native memory, stop writes again. Verify the frozen copy, restore, check the backup and revisions, then follow the host startup procedure.')}</li>
      </ol>
    </section>
    <section>
      <h2><CirclePause size={20} aria-hidden/>{t('切换中断时','If interrupted')}</h2>
      <p>{t('保持停写，使用原配置重新查看状态。目录交换开始后仅可继续恢复。旧版尚未完成的操作须在原宿主处理。',
        'Keep writers stopped and check the same profile again. After directory exchange begins, only resume is available. Finish older transitions on the original host.')}</p>
    </section>
  </main>
}
