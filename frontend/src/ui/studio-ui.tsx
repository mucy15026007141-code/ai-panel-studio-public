import type { CSSProperties, ReactNode } from 'react'
import { ArrowLeft, MessageSquareMore, Plus } from 'lucide-react'
import { Link, NavLink } from 'react-router-dom'
import type { DiscussionStatus, Guest } from '../data/contract'
import { mockMode } from '../data/gateway'
import { Portrait } from './portraits'

export function SiteHeader() {
  return (
    <header className="site-header">
      <div className="site-header-inner">
        <Link className="brand" to="/" aria-label="AI Panel Studio 圆桌大厅">
          <span className="brand-icon"><MessageSquareMore size={20} strokeWidth={2} aria-hidden /></span>
          <span>AI Panel Studio</span>
        </Link>
        <nav className="site-nav" aria-label="主导航"><NavLink to="/" end>圆桌大厅</NavLink></nav>
        <div className="header-actions">
          {mockMode && <span className="mode-label">模拟模式</span>}
          <Link className="button primary header-create" to="/discussions/new"><Plus size={17} aria-hidden /><span>发起讨论</span></Link>
        </div>
      </div>
    </header>
  )
}

export function BackLink() {
  return <Link className="back-link" to="/"><ArrowLeft size={16} aria-hidden />返回大厅</Link>
}

const roomLabels: Record<DiscussionStatus, string> = {
  draft: '待确认', running: '直播中', summarizing: '总结中', completed: '已结束', failed: '讨论中断',
}

export function RoomStatus({ status, pill = false }: { status: DiscussionStatus; pill?: boolean }) {
  return <span className={'room-status tone-' + status + (pill ? ' status-pill' : '')}><i aria-hidden />{roomLabels[status]}</span>
}

export function personColor(color: string): CSSProperties {
  return { '--person': color } as CSSProperties
}

export function Avatar({ guest, size = 'normal' }: { guest: Guest; size?: 'small' | 'normal' | 'large' }) {
  return <span className={'avatar avatar-' + size} style={personColor(guest.color)} aria-hidden><Portrait identity={guest.id} /></span>
}

export function ScreenState({ message, pending = false, onRetry }: { message: string; pending?: boolean; onRetry?: () => void }) {
  return (
    <div className="screen-state" role={pending ? 'status' : 'alert'}>
      {pending && <span className="spinner" aria-hidden />}
      <p>{message}</p>
      {onRetry && <button className="button secondary" onClick={onRetry}>重试</button>}
    </div>
  )
}

export function NotFound() {
  return <main className="studio-container subpage"><BackLink /><ScreenState message="找不到这个页面。" /></main>
}

export function PanelHeading({ icon, children, id, action }: { icon: ReactNode; children: ReactNode; id: string; action?: ReactNode }) {
  return <div className="panel-heading"><h2 id={id}>{icon}{children}</h2>{action}</div>
}
