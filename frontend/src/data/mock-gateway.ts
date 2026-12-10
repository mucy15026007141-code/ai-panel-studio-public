import { DiscussionError } from './contract'
import type { CreateDiscussion, DiscussionGateway, DiscussionListItem, DiscussionSnapshot, Guest } from './contract'
import { snapshotAt, timelineFor } from './mock-timeline'
import type { MockRoom } from './mock-timeline'
import { isActive } from './room'
import { extraProfiles, scenarioFor, topics } from './scenarios'

const prefix = 'ai-panel-studio:mock:v1:'
const roomPrefix = prefix + 'room:'
const seedKey = prefix + 'seeds'
const colors = ['#EDAD61', '#85C69D', '#C5A5ED', '#76C8D6', '#EF9D92', '#AFC777', '#A2B7F1']
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

function createDraft({ topic, expert_count = 4 }: CreateDiscussion, createdAt: number): DiscussionSnapshot {
  const trimmed = topic.trim()
  const count = Array.from(trimmed).length
  if (!count || count > 200 || !Number.isInteger(expert_count) || expert_count < 2 || expert_count > 6) {
    throw new DiscussionError('INVALID_INPUT', '议题须为 1–200 个字，专家人数须为 2 至 6 的整数。')
  }

  const profiles = [...scenarioFor(trimmed).profiles, ...extraProfiles]
  const guests: Guest[] = [
    { id: crypto.randomUUID(), role: 'host', position: 0, name: '周以宁', title: '公共议题主持人', stance: '保持中立，引导比较不同立场。', color: colors[0], status: 'idle', public_focus: null },
    ...profiles.slice(0, expert_count).map(([name, title, stance], index): Guest => ({
      id: crypto.randomUUID(), role: 'expert', position: index + 1, name, title, stance,
      color: colors[index + 1], status: 'idle', public_focus: stance,
    })),
  ]
  return {
    id: crypto.randomUUID(), topic: trimmed, expert_count, status: 'draft', guests,
    created_at: new Date(createdAt).toISOString(), started_at: null, ended_at: null, end_reason: null,
    error: null, messages: [], insights: { consensus: [], disagreements: [] }, summary: null, last_event_id: 0,
  }
}

function listItem({ id, topic, expert_count, status, started_at }: DiscussionSnapshot): DiscussionListItem {
  return { id, topic, expert_count, status, started_at }
}

export function createMockGateway(storage: Storage, clock = Date.now): DiscussionGateway {
  function read(id: string): MockRoom | null {
    const value = storage.getItem(roomPrefix + id)
    return value ? JSON.parse(value) : null
  }

  function requireRoom(id: string) {
    if (!uuid.test(id)) throw new DiscussionError('INVALID_INPUT', '讨论地址格式有误。')
    const room = read(id)
    if (!room) throw new DiscussionError('DISCUSSION_NOT_FOUND', '找不到这场讨论。')
    return room
  }

  function save(room: MockRoom) {
    storage.setItem(roomPrefix + room.draft.id, JSON.stringify(room))
  }

  function seedDemoRooms(now: number) {
    const seedIds: string[] = JSON.parse(storage.getItem(seedKey) ?? '[]')
    if (seedIds.some(id => {
      const room = read(id)
      return room && isActive(snapshotAt(room, now).status)
    })) return

    const ids = topics.map((topic, index) => {
      const startedAt = now - 1000 * (44 + index * 6)
      const draft = createDraft({ topic }, startedAt)
      save({ draft, startedAt, interval: 13000, simulateFailure: index === 2 })
      return draft.id
    })
    storage.setItem(seedKey, JSON.stringify(ids))
  }

  return {
    async list(signal) {
      signal?.throwIfAborted()
      const now = clock()
      seedDemoRooms(now)
      const items: DiscussionListItem[] = []
      for (let index = 0; index < storage.length; index += 1) {
        const key = storage.key(index)
        if (!key?.startsWith(roomPrefix)) continue
        const room = read(key.slice(roomPrefix.length))
        if (!room || room.startedAt === null) continue
        const snapshot = snapshotAt(room, now)
        if (isActive(snapshot.status)) items.push(listItem(snapshot))
      }
      items.sort((left, right) => (right.started_at ?? '').localeCompare(left.started_at ?? '') || right.id.localeCompare(left.id))
      return { items }
    },
    async create(input) {
      const draft = createDraft(input, clock())
      save({ draft, startedAt: null, interval: 3400 })
      return draft
    },
    async get(id, signal) {
      signal?.throwIfAborted()
      return snapshotAt(requireRoom(id), clock())
    },
    async start(id) {
      const room = requireRoom(id)
      const now = clock()
      const snapshot = snapshotAt(room, now)
      if (isActive(snapshot.status)) return listItem(snapshot)
      if (snapshot.status !== 'draft') throw new DiscussionError('INVALID_DISCUSSION_STATE', '该讨论已结束。')
      const updated = { ...room, startedAt: now }
      save(updated)
      return listItem(snapshotAt(updated, now))
    },
    subscribe(id, after, observer) {
      let cursor = after
      let timer: ReturnType<typeof setInterval>
      let open = false
      let closed = false

      function close() {
        closed = true
        clearInterval(timer)
      }

      function poll() {
        const room = requireRoom(id)
        const now = clock()
        const snapshot = snapshotAt(room, now)
        if (snapshot.status === 'draft' || cursor < 0 || cursor > snapshot.last_event_id) {
          close()
          observer.connection('closed')
          return
        }
        if (!open) {
          open = true
          observer.connection('connected')
        }
        for (const event of timelineFor(room).slice(cursor, snapshot.last_event_id)) {
          if (closed) return
          cursor = event.event_id
          observer.event(event)
        }
        if (!isActive(snapshot.status) && !closed) {
          close()
          observer.connection('closed')
        }
      }
      timer = setInterval(poll, 240)
      return close
    },
  }
}
