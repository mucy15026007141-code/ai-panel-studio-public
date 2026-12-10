import type { DiscussionEvent, DiscussionSnapshot, Guest, Insights, Message } from './contract'
import { reduceRoomEvent } from './room'
import { scenarioFor } from './scenarios'

export interface MockRoom {
  draft: DiscussionSnapshot
  startedAt: number | null
  interval: number
  simulateFailure?: boolean
}

type EventInput = {
  [Type in DiscussionEvent['type']]: Pick<Extract<DiscussionEvent, { type: Type }>, 'type' | 'payload'>
}[DiscussionEvent['type']]

export function timelineFor(room: MockRoom): DiscussionEvent[] {
  if (room.startedAt === null) return []
  const startedAt = room.startedAt
  const started = new Date(startedAt).toISOString()
  const { draft, interval } = room
  const [host, ...experts] = draft.guests
  const scenario = scenarioFor(draft.topic)
  const events: DiscussionEvent[] = []
  const insights: Insights = { consensus: [], disagreements: [] }
  const firstSpeeches = new Map<number, number>()
  const turnsByExpert = new Map<number, number>()
  let seq = 0

  function emit(offset: number, event: EventInput) {
    events.push({
      ...event,
      event_id: events.length + 1,
      discussion_id: draft.id,
      created_at: new Date(startedAt + offset).toISOString(),
    })
  }

  function message(offset: number, guest: Guest, kind: Message['kind'], text: string) {
    seq += 1
    emit(offset, { type: 'message.created', payload: { seq, guest_id: guest.id, kind, text, created_at: new Date(startedAt + offset).toISOString() } })
    return seq
  }

  emit(0, { type: 'discussion.status', payload: { status: 'running', started_at: started, ended_at: null, end_reason: null, error: null } })
  message(650, host, 'opening', '欢迎来到圆桌。我们先请各位说明各自的判断，并讨论哪些证据会改变这个判断。')

  const order = experts.length === 2 ? [0, 1, 0, 1] : [0, 1, 2, 0, 3, 1, 4, 2, 5, 3, 0, 1]
    .filter(index => index < experts.length)
    .slice(0, experts.length * 2)
  order.forEach((index, turn) => {
    const offset = (turn + 1) * interval
    const expert = experts[index]
    const priorTurns = turnsByExpert.get(index) ?? 0
    const focus = priorTurns ? '讨论评价标准与落地条件' : expert.stance
    const text = priorTurns ? scenario.extensions[index] : scenario.arguments[index]
    emit(offset - 1050, { type: 'guest.status', payload: { guest_id: expert.id, status: 'preparing', public_focus: focus } })
    emit(offset, { type: 'guest.status', payload: { guest_id: expert.id, status: 'speaking', public_focus: focus } })
    const currentSeq = message(offset, expert, 'expert', text ?? expert.stance)
    if (!priorTurns) firstSpeeches.set(index, currentSeq)
    turnsByExpert.set(index, priorTurns + 1)

    if (!priorTurns && (index === 1 || index === 2)) {
      const first = firstSpeeches.get(0)
      if (first !== undefined) {
        const item = { text: index === 1 ? scenario.consensus : scenario.disagreement, source_seqs: [first, currentSeq] }
        if (index === 1) insights.consensus = [item]
        else insights.disagreements = [item]
        emit(offset + 550, { type: 'insights.updated', payload: { ...insights } })
      }
    }
    emit(offset + 950, { type: 'guest.status', payload: { guest_id: expert.id, status: 'idle', public_focus: focus } })
    if (turn + 1 === experts.length) {
      message(offset + 1250, host, 'follow_up', '我们已经有了几个可以比较的立场。请各位补充可行的边界，或者说明在什么条件下会改变建议。')
    }
  })

  const summaryAt = order.length * interval + 1650
  if (room.simulateFailure) {
    emit(summaryAt, { type: 'discussion.status', payload: {
      status: 'failed', started_at: started, ended_at: new Date(startedAt + summaryAt).toISOString(),
      end_reason: null, error: { code: 'MODEL_TIMEOUT', message: '模拟讨论未能及时取得下一次模型响应。' },
    } })
    return events
  }
  const ending = { started_at: started, end_reason: 'turn_limit', error: null } as const
  const summaryText = [
    insights.consensus[0]?.text ?? '目前没有足够的证据确认共同立场。',
    insights.disagreements[0]?.text ?? '讨论中尚未出现可确认的明确冲突。',
  ].join('')
  emit(summaryAt, { type: 'discussion.status', payload: { ...ending, status: 'summarizing', ended_at: null } })
  emit(summaryAt + 1950, { type: 'summary.ready', payload: { source: 'model', text: summaryText } })
  emit(summaryAt + 1950, { type: 'discussion.status', payload: {
    ...ending, status: 'completed', ended_at: new Date(startedAt + summaryAt + 1950).toISOString(),
  } })
  return events
}

export function snapshotAt(room: MockRoom, now: number) {
  let snapshot = room.draft
  for (const event of timelineFor(room)) {
    if (Date.parse(event.created_at) > now) break
    snapshot = reduceRoomEvent(snapshot, event) ?? snapshot
  }
  return snapshot
}
