import { afterEach, expect, it, vi } from 'vitest'
import { DiscussionError } from './contract'
import { httpGateway } from './http-gateway'

class BrowserEventSource extends EventTarget {
  static CLOSED = 2
  static last: BrowserEventSource
  readyState = 0
  onerror?: () => void
  onopen?: () => void
  close = vi.fn(() => { this.readyState = BrowserEventSource.CLOSED })

  constructor(readonly url: string) {
    super()
    BrowserEventSource.last = this
  }

  message(data: unknown, lastEventId: string) {
    this.dispatchEvent(new MessageEvent('message.created', { data: JSON.stringify(data), lastEventId }))
  }
}

afterEach(() => vi.unstubAllGlobals())

it('passes the snapshot cursor and reports native reconnect without creating a new EventSource', () => {
  vi.stubGlobal('EventSource', BrowserEventSource)
  const observer = { event: vi.fn(), connection: vi.fn() }
  const close = httpGateway.subscribe('room A', 4, observer)
  const source = BrowserEventSource.last
  expect(source.url).toBe('/api/discussions/room%20A/events?after=4')
  source.onerror?.()
  expect(observer.connection).toHaveBeenCalledWith('reconnecting')
  source.onopen?.()
  source.message({ discussion_id: 'room A', event_id: 5, created_at: 'now', payload: { seq: 1 } }, '5')
  expect(observer.event).toHaveBeenCalledWith(expect.objectContaining({ event_id: 5, type: 'message.created' }))
  expect(BrowserEventSource.last).toBe(source)
  close()
  source.onopen?.()
  source.message({ discussion_id: 'room A', event_id: 6, created_at: 'now', payload: { seq: 2 } }, '6')
  expect(observer.event).toHaveBeenCalledTimes(1)
  expect(observer.connection.mock.calls).toEqual([['reconnecting'], ['connected']])
})

it.each(['wrong-room', 'bad-cursor', 'missing-payload'])('forces snapshot recovery when a named SSE event has %s', kind => {
  vi.stubGlobal('EventSource', BrowserEventSource)
  const observer = { event: vi.fn(), connection: vi.fn() }
  const close = httpGateway.subscribe('A', 1, observer)
  const source = BrowserEventSource.last
  source.message({
    discussion_id: kind === 'wrong-room' ? 'B' : 'A', event_id: 2, created_at: 'now',
    payload: kind === 'missing-payload' ? undefined : { seq: 1 },
  }, kind === 'bad-cursor' ? '3' : '2')
  expect(observer.event).not.toHaveBeenCalled()
  expect(observer.connection).toHaveBeenCalledExactlyOnceWith('closed')
  close()
  expect(source.close).toHaveBeenCalledTimes(1)
})

it('normalizes unavailable service and preserves public HTTP errors', async () => {
  const request = vi.fn()
    .mockRejectedValueOnce(new TypeError('Failed to fetch'))
    .mockResolvedValueOnce(new Response(JSON.stringify({ error: { code: 'DISCUSSION_NOT_FOUND', message: '找不到讨论' } }), { status: 404 }))
  vi.stubGlobal('fetch', request)
  await expect(httpGateway.list()).rejects.toBeInstanceOf(DiscussionError)
  await expect(httpGateway.get('missing')).rejects.toMatchObject({ code: 'DISCUSSION_NOT_FOUND', message: '找不到讨论' })
})
