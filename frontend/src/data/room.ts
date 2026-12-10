import type { DiscussionEvent, DiscussionSnapshot, DiscussionStatus } from './contract'

export function isActive(status: DiscussionStatus) {
  return status === 'running' || status === 'summarizing'
}

// null means this event cannot safely follow the snapshot.
export function reduceRoomEvent(room: DiscussionSnapshot, event: DiscussionEvent): DiscussionSnapshot | null {
  if (event.discussion_id !== room.id || event.event_id <= room.last_event_id) return room
  if (event.event_id !== room.last_event_id + 1) return null

  const next = { ...room, last_event_id: event.event_id }
  switch (event.type) {
    case 'discussion.status':
      return { ...next, ...event.payload }
    case 'guest.status':
      return {
        ...next,
        guests: room.guests.map(guest => guest.id === event.payload.guest_id
          ? { ...guest, status: event.payload.status, public_focus: event.payload.public_focus }
          : guest),
      }
    case 'message.created': {
      const lastSeq = room.messages.at(-1)?.seq ?? 0
      if (event.payload.seq <= lastSeq) return next
      if (event.payload.seq !== lastSeq + 1) return null
      return { ...next, messages: [...room.messages, event.payload] }
    }
    case 'insights.updated':
      return { ...next, insights: event.payload }
    case 'summary.ready':
      return { ...next, summary: event.payload }
  }
}
