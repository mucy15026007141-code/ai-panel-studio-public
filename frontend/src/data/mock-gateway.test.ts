import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DiscussionEvent } from './contract'
import { createMockGateway } from './mock-gateway'

const clockStart = Date.parse('2026-11-27T00:00:00Z')

function memoryStorage(): Storage {
  const items = new Map<string, string>()
  return {
    get length() { return items.size },
    clear: () => items.clear(),
    getItem: key => items.get(key) ?? null,
    key: index => [...items.keys()][index] ?? null,
    removeItem: key => { items.delete(key) },
    setItem: (key, value) => { items.set(key, value) },
  }
}

afterEach(() => vi.useRealTimers())

describe('mock discussion gateway', () => {
  it('replays only later events in the requested room after an observer leaves', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(clockStart)
    const gateway = createMockGateway(memoryStorage())
    const first = await gateway.create({ topic: '学校应如何允许使用 AI？', expert_count: 3 })
    const second = await gateway.create({ topic: '如何验证四天工作制？', expert_count: 2 })
    await gateway.start(first.id)
    await gateway.start(second.id)
    await vi.advanceTimersByTimeAsync(4200)
    const checkpoint = await gateway.get(first.id)
    const firstListener: DiscussionEvent[] = []
    const stop = gateway.subscribe(first.id, checkpoint.last_event_id, { event: event => firstListener.push(event), connection: () => {} })
    stop()

    await vi.advanceTimersByTimeAsync(4500)
    const missed: DiscussionEvent[] = []
    const disconnect = gateway.subscribe(first.id, checkpoint.last_event_id, { event: event => missed.push(event), connection: () => {} })
    await vi.advanceTimersByTimeAsync(250)
    disconnect()
    const latest = await gateway.get(first.id)
    expect(firstListener).toHaveLength(0)
    expect(missed.length).toBeGreaterThan(0)
    expect(missed.map(event => event.event_id)).toEqual(
      Array.from({ length: latest.last_event_id - checkpoint.last_event_id }, (_, index) => checkpoint.last_event_id + index + 1),
    )
    expect(new Set(missed.map(event => event.discussion_id))).toEqual(new Set([first.id]))
    expect((await gateway.get(second.id)).topic).toBe(second.topic)
  })

  it('publishes only distinct expert evidence and leaves two agreeing experts without a disagreement', async () => {
    let now = clockStart
    const gateway = createMockGateway(memoryStorage(), () => now)
    const draft = await gateway.create({ topic: '图书馆如何延长开放时间？', expert_count: 2 })
    await gateway.start(draft.id)
    now += 19000
    const complete = await gateway.get(draft.id)
    expect(complete.status).toBe('completed')
    expect(complete.summary?.text).toContain('尚未出现可确认的明确冲突')
    expect(complete.insights.disagreements).toEqual([])
    expect(complete.insights.consensus).toHaveLength(1)
    const evidence = complete.insights.consensus[0].source_seqs.map(seq => complete.messages.find(message => message.seq === seq))
    expect(evidence.every(message => message?.kind === 'expert')).toBe(true)
    expect(new Set(evidence.map(message => message?.guest_id)).size).toBe(2)
  })
})
