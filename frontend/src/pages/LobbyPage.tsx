import { useEffect, useState } from 'react'
import { ArrowRight, MessageCircleMore, Plus, Radio, UsersRound } from 'lucide-react'
import { Link } from 'react-router-dom'
import { discussions } from '../data/gateway'
import type { DiscussionListItem } from '../data/contract'
import { RoomStatus, ScreenState } from '../ui/studio-ui'
import { RoundtableArt } from '../ui/portraits'

export function LobbyPage() {
  const [rooms, setRooms] = useState<DiscussionListItem[]>()
  const [error, setError] = useState<string>()
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    let busy = false
    async function refresh() {
      if (busy) return
      busy = true
      try {
        const { items } = await discussions.list(controller.signal)
        if (!controller.signal.aborted) {
          setRooms(items)
          setError(undefined)
        }
      } catch (error) {
        if (!controller.signal.aborted) setError(error instanceof Error ? error.message : '无法刷新讨论列表。')
      } finally {
        busy = false
      }
    }
    void refresh()
    const timer = setInterval(refresh, 3000)
    return () => {
      controller.abort()
      clearInterval(timer)
    }
  }, [retry])

  return (
    <main className="studio-container lobby">
      <section className="studio-hero" aria-labelledby="hero-title">
        <div className="hero-copy">
          <h1 id="hero-title">让观点上桌。<em>让讨论发生。</em></h1>
          <p>发起一场 AI 圆桌，实时观看不同观点交锋。</p>
          <Link className="button primary hero-cta" to="/discussions/new"><Plus size={20} aria-hidden />发起讨论</Link>
        </div>
        <RoundtableArt />
      </section>
      <section className="room-list" aria-labelledby="discussion-list-title">
        <div className="section-title">
          <h2 id="discussion-list-title"><Radio size={23} aria-hidden />正在进行</h2>
          {rooms && <span className="list-count">{rooms.length} 场讨论</span>}
        </div>
        <div className="list-frame">
          {error && <ScreenState message={error} onRetry={() => setRetry(value => value + 1)} />}
          {!rooms && !error && <ScreenState message="正在读取讨论…" pending />}
          {rooms?.length === 0 && !error && <p className="inline-empty">暂无进行中的讨论。你可以发起一场新的讨论。</p>}
          {!!rooms?.length && <>
            <div className="list-columns" aria-hidden><span>议题</span><span>阵容</span><span>状态</span><span /></div>
            <ul className="discussion-rows">
              {rooms.map(room => (
                <li key={room.id}>
                  <Link className="discussion-row" to={'/discussions/' + room.id}>
                    <span className="row-topic"><span className="row-icon" aria-hidden><MessageCircleMore size={17} /></span><span>{room.topic}</span></span>
                    <span className="row-roster"><UsersRound size={18} aria-hidden />{room.expert_count} 位专家</span>
                    <RoomStatus status={room.status} />
                    <span className="row-enter" aria-hidden>进入讨论<ArrowRight size={16} /></span>
                  </Link>
                </li>
              ))}
            </ul>
          </>}
        </div>
      </section>
    </main>
  )
}
