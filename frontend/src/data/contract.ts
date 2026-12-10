// Public projections in docs/API.md. Internal nomination and model fields stay out.
export type DiscussionStatus = 'draft' | 'running' | 'summarizing' | 'completed' | 'failed'
export type EndReason = 'turn_limit' | 'time_limit' | 'no_candidate'
export type GuestStatus = 'idle' | 'preparing' | 'speaking'

export interface PublicError {
  code: string
  message: string
}

export interface Guest {
  id: string
  role: 'host' | 'expert'
  position: number
  name: string
  title: string
  stance: string
  color: string
  status: GuestStatus
  public_focus: string | null
}

export interface Message {
  seq: number
  guest_id: string
  kind: 'opening' | 'expert' | 'follow_up'
  text: string
  created_at: string
}

export interface InsightItem {
  text: string
  source_seqs: number[]
}

export interface Insights {
  consensus: InsightItem[]
  disagreements: InsightItem[]
}

export interface Summary {
  text: string
  source: 'model' | 'fallback'
}

export interface DiscussionListItem {
  id: string
  topic: string
  expert_count: number
  status: DiscussionStatus
  started_at: string | null
}

export interface DiscussionSnapshot extends DiscussionListItem {
  created_at: string
  ended_at: string | null
  end_reason: EndReason | null
  error: PublicError | null
  guests: Guest[]
  messages: Message[]
  insights: Insights
  summary: Summary | null
  last_event_id: number
}

export interface CreateDiscussion {
  topic: string
  expert_count?: number
}

interface EventPayloads {
  'discussion.status': Pick<DiscussionSnapshot, 'status' | 'started_at' | 'ended_at' | 'end_reason' | 'error'>
  'guest.status': { guest_id: string; status: GuestStatus; public_focus: string | null }
  'message.created': Message
  'insights.updated': Insights
  'summary.ready': Summary
}

export type DiscussionEvent = {
  [Type in keyof EventPayloads]: {
    type: Type
    discussion_id: string
    event_id: number
    created_at: string
    payload: EventPayloads[Type]
  }
}[keyof EventPayloads]

export interface RoomObserver {
  event: (event: DiscussionEvent) => void
  connection: (state: 'connected' | 'reconnecting' | 'closed') => void
}

export interface DiscussionGateway {
  list(signal?: AbortSignal): Promise<{ items: DiscussionListItem[] }>
  create(request: CreateDiscussion): Promise<DiscussionSnapshot>
  get(id: string, signal?: AbortSignal): Promise<DiscussionSnapshot>
  start(id: string): Promise<DiscussionListItem>
  subscribe(id: string, after: number, observer: RoomObserver): () => void
}

export class DiscussionError extends Error implements PublicError {
  constructor(public code: string, message: string) {
    super(message)
    this.name = 'DiscussionError'
  }
}
