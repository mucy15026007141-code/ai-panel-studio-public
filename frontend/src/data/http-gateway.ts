import { DiscussionError } from './contract'
import type { DiscussionEvent, DiscussionGateway } from './contract'

const eventTypes: DiscussionEvent['type'][] = [
  'discussion.status', 'guest.status', 'message.created', 'insights.updated', 'summary.ready',
]

async function jsonRequest<T>(path: string, options?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(path, options)
  } catch (error) {
    if (options?.signal?.aborted) throw error
    throw new DiscussionError('INTERNAL_ERROR', '暂时无法连接后端服务。')
  }
  const body = await response.json().catch(() => null)
  if (response.ok && body && typeof body === 'object') return body as T
  const { code, message } = body?.error ?? {}
  throw new DiscussionError(
    typeof code === 'string' ? code : 'INTERNAL_ERROR',
    typeof message === 'string' ? message : '暂时无法读取讨论。',
  )
}

function roomPath(id: string) {
  return '/api/discussions/' + encodeURIComponent(id)
}

export const httpGateway: DiscussionGateway = {
  list: signal => jsonRequest('/api/discussions', { signal }),
  create: input => jsonRequest('/api/discussions', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(input),
  }),
  get: (id, signal) => jsonRequest(roomPath(id), { signal }),
  start: id => jsonRequest(roomPath(id) + '/start', { method: 'POST' }),
  subscribe(id, after, observer) {
    const source = new EventSource(roomPath(id) + '/events?after=' + after)
    let closed = false

    function close() {
      if (closed) return
      closed = true
      source.onopen = null
      source.onerror = null
      for (const type of eventTypes) source.removeEventListener(type, onMessage)
      source.close()
    }

    function onMessage(raw: Event) {
      if (closed) return
      const message = raw as MessageEvent<string>
      let event: DiscussionEvent
      try {
        event = { ...JSON.parse(message.data), type: message.type }
        if (!Number.isSafeInteger(event.event_id) || event.event_id < 1 ||
            String(event.event_id) !== message.lastEventId || event.discussion_id !== id ||
            typeof event.created_at !== 'string' || !event.payload ||
            typeof event.payload !== 'object' || Array.isArray(event.payload)) {
          throw new Error('Invalid discussion event')
        }
      } catch {
        close()
        observer.connection('closed')
        return
      }
      observer.event(event)
    }

    source.onopen = () => { if (!closed) observer.connection('connected') }
    source.onerror = () => {
      if (closed) return
      if (source.readyState === EventSource.CLOSED) {
        close()
        observer.connection('closed')
      } else {
        observer.connection('reconnecting')
      }
    }
    for (const type of eventTypes) source.addEventListener(type, onMessage)
    return close
  },
}
