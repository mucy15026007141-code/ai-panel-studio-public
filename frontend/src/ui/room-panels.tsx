import { useLayoutEffect, useRef } from 'react'
import { ArrowDown, ArrowUpRight, AudioLines, CircleCheck, FileText, MessageSquareText, Split, UsersRound, Zap } from 'lucide-react'
import type { DiscussionStatus, Guest, GuestStatus, InsightItem, Insights, Message, Summary } from '../data/contract'
import { Avatar, PanelHeading, personColor } from './studio-ui'

const guestStatus: Record<GuestStatus, string> = { idle: '待机', preparing: '准备发言', speaking: '发言中' }
const time = new Intl.DateTimeFormat('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })

export function RosterPanel({ guests, visible }: { guests: Guest[]; visible: boolean }) {
  return (
    <section id="roster-panel" className="room-panel roster-panel" data-visible={visible} aria-labelledby="roster-title">
      <PanelHeading id="roster-title" icon={<UsersRound size={19} aria-hidden />}>嘉宾阵容</PanelHeading>
      <div className="panel-scroll roster-scroll" tabIndex={0} aria-label="嘉宾列表">
        {guests.map(guest => (
          <article key={guest.id} className={'roster-member agent-' + guest.status} style={personColor(guest.color)}>
            <div className="person-row">
              <Avatar guest={guest} />
              <div className="person-details"><h3>{guest.name}</h3><p>{guest.title}</p></div>
            </div>
            <div className="member-state">
              {guest.role === 'host' ? <span className="host-label">主持人</span> :
                <><span className={'agent-status agent-' + guest.status}>{guest.status === 'speaking' ? <AudioLines size={13} aria-hidden /> : <i aria-hidden />}{guestStatus[guest.status]}</span>
                  <span className="member-focus">{guest.public_focus ?? guest.stance}</span></>}
            </div>
          </article>
        ))}
      </div>
    </section>
  )
}

export interface TranscriptTarget {
  seq: number
}

export function TranscriptPanel({ messages, guestById, visible, reference, status }: {
  messages: Message[]
  guestById: Map<string, Guest>
  visible: boolean
  reference: TranscriptTarget | null
  status: DiscussionStatus
}) {
  const scroller = useRef<HTMLDivElement>(null)
  const follow = useRef(true)
  const hasScrolledToReference = useRef<TranscriptTarget | null>(null)
  const lastMessage = messages.at(-1)?.seq

  useLayoutEffect(() => {
    const container = scroller.current
    if (!container) return
    if (reference && hasScrolledToReference.current !== reference) {
      const item = container.querySelector<HTMLElement>(`[data-message-seq="${reference.seq}"]`)
      if (item) {
        follow.current = false
        hasScrolledToReference.current = reference
        container.scrollTop += item.getBoundingClientRect().top - container.getBoundingClientRect().top - 12
        item.focus({ preventScroll: true })
      }
    } else if (follow.current) {
      container.scrollTop = container.scrollHeight
    }
  }, [lastMessage, reference, visible])

  function latest() {
    if (scroller.current) scroller.current.scrollTop = scroller.current.scrollHeight
    follow.current = true
  }

  return (
    <section id="transcript-panel" className="room-panel transcript-panel" data-visible={visible} aria-labelledby="transcript-title">
      <PanelHeading id="transcript-title" icon={<MessageSquareText size={19} aria-hidden />}
        action={messages.length > 1 && <button className="small-action" onClick={latest}><ArrowDown size={13} aria-hidden />跳到最新</button>}>现场 Transcript</PanelHeading>
      <div className="panel-scroll transcript-scroll" role="log" aria-label="现场发言" tabIndex={0} ref={scroller}
        onScroll={event => {
          const item = event.currentTarget
          follow.current = item.scrollHeight - item.scrollTop - item.clientHeight < 50
        }}>
        {!messages.length && <p className="panel-empty">{status === 'failed' ? '讨论已中断，暂无已提交发言。' : '等待主持人开场…'}</p>}
        <ol className="transcript-items">
          {messages.map(message => {
            const guest = guestById.get(message.guest_id)
            if (!guest) return null
            const speaking = lastMessage === message.seq && guest.status === 'speaking'
            return (
              <li key={message.seq} tabIndex={-1} data-message-seq={message.seq} className={'transcript-item' + (reference?.seq === message.seq ? ' cited-message' : '') + (speaking ? ' speaking-message' : '')} style={personColor(guest.color)}>
                <time dateTime={message.created_at}>{time.format(new Date(message.created_at))}</time>
                <div>
                  <div className="message-byline"><Avatar guest={guest} size="small" /><strong>{guest.name}</strong><span>{guest.title}</span>
                    {speaking && <span className="speaking-label" aria-hidden><AudioLines size={14} />发言中</span>}</div>
                  <p>{message.text}</p>
                </div>
              </li>
            )
          })}
        </ol>
      </div>
    </section>
  )
}

function InsightGroup({ kind, items, messages, guestById, onReference }: {
  kind: 'consensus' | 'disagreements'
  items: InsightItem[]
  messages: Map<number, Message>
  guestById: Map<string, Guest>
  onReference: (seq: number) => void
}) {
  const consensus = kind === 'consensus'
  return (
    <div className={'insight-group group-' + kind}>
      <h3>{consensus ? <CircleCheck size={18} aria-hidden /> : <Zap size={18} aria-hidden />}{consensus ? '共识' : '分歧'}</h3>
      {!items.length ? <p className="insight-empty">暂无足够证据。</p> : items.map(item => (
        <article className="insight-item" key={item.source_seqs.join(',') + item.text}>
          <p>{item.text}</p>
          <div className="evidence-list" aria-label="相关发言">
            {item.source_seqs.map(seq => {
              const message = messages.get(seq)
              const guest = message && guestById.get(message.guest_id)
              return guest && <button key={seq} className="evidence-link" onClick={() => onReference(seq)}
                aria-label={`查看第 ${seq} 条发言 · ${guest.name}`}><span>#{seq} · {guest.name}</span><ArrowUpRight size={13} aria-hidden /></button>
            })}
          </div>
        </article>
      ))}
    </div>
  )
}

export function InsightsPanel({ insights, summary, summarizing, messages, guestById, visible, onReference }: {
  insights: Insights
  summary: Summary | null
  summarizing: boolean
  messages: Message[]
  guestById: Map<string, Guest>
  visible: boolean
  onReference: (seq: number) => void
}) {
  const bySequence = new Map(messages.map(message => [message.seq, message]))
  return (
    <section id="insights-panel" className="room-panel insights-panel" data-visible={visible} aria-labelledby="insights-title">
      <PanelHeading id="insights-title" icon={<Split size={19} aria-hidden />}>共识与分歧</PanelHeading>
      <div className="panel-scroll insights-scroll" tabIndex={0} aria-label="讨论要点与总结">
        <InsightGroup kind="consensus" items={insights.consensus} messages={bySequence} guestById={guestById} onReference={onReference} />
        <InsightGroup kind="disagreements" items={insights.disagreements} messages={bySequence} guestById={guestById} onReference={onReference} />
        {(summarizing || summary) && <section className="room-summary" aria-labelledby="summary-title">
          <h3 id="summary-title"><FileText size={17} aria-hidden />主持人总结</h3>
          {summary ? <>{summary.source === 'fallback' && <span className="field-hint">自动整理</span>}<p>{summary.text}</p></> : <p role="status">正在整理讨论要点…</p>}
        </section>}
      </div>
    </section>
  )
}
