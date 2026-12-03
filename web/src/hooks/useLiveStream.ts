import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { API_BASE } from '../api/client'

/**
 * Keeps the REST queries fresh from the SSE stream (docs/08-frontend.md#data-flow).
 * EventSource reconnects on its own; every open or snapshot_ready refreshes the
 * header stats and the map snapshot, and every event refreshes the Events feed.
 */
export function useLiveStream(): void {
  const queryClient = useQueryClient()

  useEffect(() => {
    const source = new EventSource(`${API_BASE}/live/stream`)
    const refresh = () => {
      void queryClient.invalidateQueries({ queryKey: ['stats'] })
      void queryClient.invalidateQueries({ queryKey: ['snapshot'] })
    }
    const refreshEvents = () => {
      void queryClient.invalidateQueries({ queryKey: ['events'] })
    }
    const refreshAll = () => {
      refresh()
      refreshEvents()
      void queryClient.invalidateQueries({ queryKey: ['arrivals'] })
      void queryClient.invalidateQueries({ queryKey: ['anomalies'] })
      void queryClient.invalidateQueries({ queryKey: ['briefing'] })
    }

    source.addEventListener('snapshot_ready', refresh)
    source.addEventListener('open', refreshAll)
    source.addEventListener('event', refreshEvents)

    return () => {
      source.removeEventListener('snapshot_ready', refresh)
      source.removeEventListener('open', refreshAll)
      source.removeEventListener('event', refreshEvents)
      source.close()
    }
  }, [queryClient])
}
