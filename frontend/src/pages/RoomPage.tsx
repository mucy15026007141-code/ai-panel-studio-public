import { useState } from 'react'
import { MessageSquareText, Split, UsersRound } from 'lucide-react'
import { Navigate } from 'react-router-dom'
import { useDiscussion } from '../data/use-discussion'
import { BackLink, RoomStatus, ScreenState } from '../ui/studio-ui'
import { InsightsPanel, RosterPanel, TranscriptPanel } from '../ui/room-panels'
import type { TranscriptTarget } from '../ui/room-panels'

const views = [
  { id: 'roster', label: '嘉宾阵容', icon: UsersRound },
  { id: 'transcript', label: '现场发言', icon: MessageSquareText },
  { id: 'insights', label: '讨论要点', icon: Split },
] as const

export function RoomPage({ id }: { id: string }) {
  const { view, retry } = useDiscussion(id, true)
  const [visible, setVisible] = useState<(typeof views)[number]['id']>('transcript')
  const [reference, setReference] = useState<TranscriptTarget | null>(null)

  if (view.phase !== 'ready') return (
    <main className="studio-container subpage">
      <BackLink />
      {view.phase === 'loading' ? <ScreenState message="正在进入演播厅…" pending /> : <ScreenState message={view.message} onRetry={retry} />}
    </main>
  )
  const { room, connection } = view
  if (room.status === 'draft') return <Navigate replace to={'/discussions/' + id + '/confirm'} />
  const guestById = new Map(room.guests.map(guest => [guest.id, guest]))

  function showReference(seq: number) {
    setVisible('transcript')
    setReference({ seq })
  }

  return (
    <main className="room-shell">
      <div className="room-header">
        <BackLink />
        <div className="room-heading"><h1>{room.topic}</h1><RoomStatus status={room.status} pill /></div>
        {(connection === 'connecting' || connection === 'reconnecting') && <p className="room-notice" role="status">{connection === 'connecting' ? '正在连接实时讨论…' : '实时连接已断开，正在重连…'}</p>}
        {connection === 'offline' && <div className="room-notice" role="status">实时连接暂未恢复。<button className="small-action" onClick={retry}>重新连接</button></div>}
        {room.error && <p className="room-notice error-notice" role="alert">{room.error.message}</p>}
      </div>
      <div className="room-switcher" role="group" aria-label="演播厅分区">
        {views.map(({ id, label, icon: Icon }) => <button key={id} aria-pressed={visible === id} aria-controls={id + '-panel'} onClick={() => setVisible(id)}>
          <Icon size={15} aria-hidden />{label}
        </button>)}
      </div>
      <div className="room-grid">
        <RosterPanel guests={room.guests} visible={visible === 'roster'} />
        <TranscriptPanel messages={room.messages} guestById={guestById} visible={visible === 'transcript'}
          reference={reference} status={room.status} />
        <InsightsPanel insights={room.insights} summary={room.summary} summarizing={room.status === 'summarizing'}
          messages={room.messages} guestById={guestById} visible={visible === 'insights'} onReference={showReference} />
      </div>
    </main>
  )
}
