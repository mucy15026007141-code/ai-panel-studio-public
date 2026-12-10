import { describe, expect, it } from 'vitest'
import type { DiscussionSnapshot } from './contract'
import { reduceRoomEvent } from './room'

const roomId = '6cdd0b3a-2dca-47b0-8cd1-f15784b3d897'
const otherId = '9853df4d-6d23-4e6a-9654-55b5557d5941'
const date = '2026-11-27T00:00:00.000Z'
const snapshot: DiscussionSnapshot = {
  id: roomId, status: 'running', topic: '公开讨论', expert_count: 2, created_at: date,
  started_at: date, ended_at: null, end_reason: null, error: null, summary: null,
  guests: [], messages: [], insights: { consensus: [{ text: '现有共识', source_seqs: [1, 2] }], disagreements: [] },
  last_event_id: 5,
}

describe('room event folding', () => {
  it('ignores replayed and cross-room events, and flags a gap for snapshot recovery', () => {
    const event = { type: 'insights.updated', discussion_id: roomId, event_id: 5, created_at: date, payload: { consensus: [], disagreements: [] } } as const
    const payload = { consensus: [], disagreements: [] }
    expect(reduceRoomEvent(snapshot, { ...event, payload })).toBe(snapshot)
    expect(reduceRoomEvent(snapshot, { ...event, discussion_id: otherId, event_id: 6, payload })).toBe(snapshot)
    expect(reduceRoomEvent(snapshot, { ...event, event_id: 7, payload })).toBeNull()
  })

  it('replaces an earlier insight with an empty valid snapshot', () => {
    const updated = reduceRoomEvent(snapshot, {
      type: 'insights.updated', discussion_id: roomId, event_id: 6, created_at: date,
      payload: { consensus: [], disagreements: [] },
    })
    expect(updated).toMatchObject({ last_event_id: 6, insights: { consensus: [], disagreements: [] } })
  })
})
