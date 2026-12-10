import { afterEach, expect, it, vi } from 'vitest'
import type { DiscussionEvent, DiscussionSnapshot, RoomObserver } from './contract'
import { observeDiscussion } from './observe-discussion'
import type { DiscussionView } from './observe-discussion'

const date = '2026-11-27T00:00:00Z'
const room = (id: string, cursor = 1): DiscussionSnapshot => ({
  id, topic: id, status: 'running', last_event_id: cursor, expert_count: 2, created_at: date,
  started_at: date, ended_at: null, end_reason: null, error: null, summary: null, guests: [], messages: [],
  insights: { consensus: [], disagreements: [] },
})

function message(id: string, cursor: number, seq = 1): Extract<DiscussionEvent, { type: 'message.created' }> {
  return {
    type: 'message.created', discussion_id: id, event_id: cursor, created_at: date,
    payload: { seq, text: id + '的发言', guest_id: id + '-host', created_at: date, kind: 'opening' },
  }
}

function gateway(...snapshots: DiscussionSnapshot[]) {
  const streams: Array<{ id: string; after: number; observer: RoomObserver; close: ReturnType<typeof vi.fn> }> = []
  const get = vi.fn(async (_id: string, _signal?: AbortSignal) => {
    const snapshot = snapshots.shift()
    if (!snapshot) throw new Error('无法读取讨论')
    return snapshot
  })
  const subscribe = vi.fn((id: string, after: number, observer: RoomObserver) => {
    const close = vi.fn()
    streams.push({ id, after, observer, close })
    return close
  })
  return { get, streams, subscribe }
}

afterEach(() => vi.useRealTimers())

it('subscribes from the snapshot cursor, folds a replay once and keeps the original native reconnect', async () => {
  const api = gateway(room('甲'))
  const views: DiscussionView[] = []
  const stop = observeDiscussion(api, '甲', true, view => views.push(view))
  await Promise.resolve()
  const [stream] = api.streams
  expect(stream).toMatchObject({ id: '甲', after: 1 })
  stream.observer.connection('connected')
  stream.observer.event(message('甲', 2))
  stream.observer.connection('reconnecting')
  expect(views.at(-1)).toMatchObject({ connection: 'reconnecting' })
  stream.observer.connection('connected')
  stream.observer.event(message('甲', 2))
  stream.observer.event(message('乙', 3, 2))
  stream.observer.event(message('甲', 3, 2))
  expect(views.at(-1)).toMatchObject({ room: { last_event_id: 3, messages: [message('甲', 2).payload, message('甲', 3, 2).payload] } })
  expect(api.get).toHaveBeenCalledTimes(1)
  expect(api.subscribe).toHaveBeenCalledTimes(1)
  stop()
  expect(stream.close).toHaveBeenCalledTimes(1)
})

it('treats a gap as unsafe, ignores queued old callbacks and resumes from a newer snapshot', async () => {
  vi.useFakeTimers()
  const api = gateway(room('甲'), { ...room('甲', 4), messages: [message('甲', 3).payload] })
  const views: DiscussionView[] = []
  const stop = observeDiscussion(api, '甲', true, view => views.push(view))
  await Promise.resolve()
  const [stale] = api.streams
  stale.observer.event(message('甲', 4))
  stale.observer.event(message('甲', 2))
  stale.observer.connection('connected')
  expect(views.at(-1)).toMatchObject({ connection: 'reconnecting', room: { last_event_id: 1, messages: [] } })
  expect(stale.close).toHaveBeenCalledTimes(1)
  await vi.runOnlyPendingTimersAsync()
  const fresh = api.streams[1]
  expect(fresh.after).toBe(4)
  stale.observer.event(message('甲', 5, 2))
  fresh.observer.event(message('甲', 5, 2))
  expect(views.at(-1)).toMatchObject({ room: { last_event_id: 5, messages: [{ seq: 1 }, { seq: 2 }] } })
  stop()
  expect(fresh.close).toHaveBeenCalledTimes(1)
})

it('aborts a room switch before a late snapshot can open a stream and ignores callbacks after leaving', async () => {
  const api = gateway(room('乙'), room('乙'))
  let finishA!: (snapshot: DiscussionSnapshot) => void
  api.get.mockImplementationOnce(() => new Promise(resolve => { finishA = resolve }))
  const a = vi.fn()
  const b = vi.fn()
  const stopA = observeDiscussion(api, '甲', true, a)
  const oldSignal = api.get.mock.calls[0][1]
  stopA()
  const stopB = observeDiscussion(api, '乙', true, b)
  finishA(room('甲'))
  await Promise.resolve()
  expect(oldSignal?.aborted).toBe(true)
  expect(a).not.toHaveBeenCalled()
  expect(api.streams.map(stream => stream.id)).toEqual(['乙'])
  const [stream] = api.streams
  stopB()
  b.mockClear()
  stream.observer.event(message('乙', 2))
  expect(stream.close).toHaveBeenCalledTimes(1)
  expect(b).not.toHaveBeenCalled()
})

it('resolves a closed live subscription by reading the terminal snapshot and opening no new stream', async () => {
  vi.useFakeTimers()
  const terminal = { ...room('甲', 3), status: 'failed' as const, error: { code: 'MODEL_ERROR', message: '讨论失败' } }
  const api = gateway(room('甲'), terminal)
  const sink = vi.fn()
  const stop = observeDiscussion(api, '甲', true, sink)
  await Promise.resolve()
  api.streams[0].observer.connection('closed')
  await vi.runOnlyPendingTimersAsync()
  expect(sink).toHaveBeenLastCalledWith({ phase: 'ready', room: terminal, connection: 'closed' })
  expect(api.subscribe).toHaveBeenCalledTimes(1)
  stop()
})
