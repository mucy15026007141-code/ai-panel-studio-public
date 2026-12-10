import type { DiscussionGateway, DiscussionSnapshot } from './contract'
import { isActive, reduceRoomEvent } from './room'

type Connection = 'connecting' | 'connected' | 'reconnecting' | 'offline' | 'closed'
export type DiscussionView =
  | { phase: 'error'; message: string }
  | { phase: 'ready'; room: DiscussionSnapshot; connection: Connection }

type Subscription = { close?: () => void }

export function observeDiscussion(
  gateway: Pick<DiscussionGateway, 'get' | 'subscribe'>,
  id: string,
  live: boolean,
  onView: (view: DiscussionView) => void,
): () => void {
  const controller = new AbortController()
  let current: DiscussionSnapshot | undefined
  let active: Subscription | undefined
  let timer: ReturnType<typeof setTimeout> | undefined
  let attemptedRecovery = false

  function publish(connection: Connection) {
    if (current && !controller.signal.aborted) onView({ phase: 'ready', room: current, connection })
  }

  function detach() {
    const previous = active
    active = undefined
    previous?.close?.()
  }

  function recover() {
    detach()
    if (attemptedRecovery) {
      publish('offline')
      return
    }
    attemptedRecovery = true
    publish('reconnecting')
    timer = setTimeout(() => { void load() }, 650)
  }

  function attach(after: number) {
    const stream: Subscription = {}
    active = stream
    stream.close = gateway.subscribe(id, after, {
      event(event) {
        if (active !== stream || !current || controller.signal.aborted) return
        const next = reduceRoomEvent(current, event)
        if (!next) {
          recover()
          return
        }
        if (next === current) return
        current = next
        attemptedRecovery = false
        if (!isActive(next.status)) {
          detach()
          publish('closed')
        } else {
          publish('connected')
        }
      },
      connection(state) {
        if (active !== stream || controller.signal.aborted) return
        if (state === 'closed') recover()
        else publish(state)
      },
    })
    // An adapter may synchronously detect a closed or invalid stream.
    if (active !== stream) stream.close()
  }

  async function load() {
    try {
      const snapshot = await gateway.get(id, controller.signal)
      if (controller.signal.aborted) return
      if (snapshot.id !== id || (current && snapshot.last_event_id < current.last_event_id)) {
        throw new Error('无法读取本场的最新讨论。')
      }
      if (current && snapshot.last_event_id > current.last_event_id) attemptedRecovery = false
      current = snapshot
      const subscribe = live && isActive(snapshot.status)
      publish(subscribe ? 'connecting' : 'closed')
      if (subscribe && !controller.signal.aborted) attach(snapshot.last_event_id)
    } catch (error) {
      if (controller.signal.aborted) return
      detach()
      if (current) publish('offline')
      else onView({ phase: 'error', message: error instanceof Error ? error.message : '无法读取讨论。' })
    }
  }

  void load()
  return () => {
    controller.abort()
    clearTimeout(timer)
    detach()
  }
}
