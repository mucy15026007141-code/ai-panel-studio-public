import { useEffect, useState } from 'react'
import { discussions } from './gateway'
import { observeDiscussion } from './observe-discussion'
import type { DiscussionView } from './observe-discussion'

const loading = { phase: 'loading' } as const

export function useDiscussion(id: string, live: boolean) {
  const [request, setRequest] = useState(0)
  const [view, setView] = useState<{ id: string; live: boolean; request: number; view: DiscussionView }>()

  useEffect(() => observeDiscussion(discussions, id, live, view => {
    setView({ id, live, request, view })
  }), [id, live, request])

  return {
    view: view?.id === id && view.live === live && view.request === request ? view.view : loading,
    retry: () => setRequest(value => value + 1),
  }
}
