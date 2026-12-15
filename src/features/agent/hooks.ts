import { useSyncExternalStore } from 'react'
import { useQuery } from '@tanstack/react-query'
import { getSyncState, subscribeSync, type SyncState } from '@/services/storeSync'
import { toolsService } from '@/services'

/** The record store's state: mode (disk / read-only / ...), the agent, who you are, banners. */
export function useSync(): SyncState {
  return useSyncExternalStore(subscribeSync, getSyncState)
}

/** Can records be changed right now (connected, data folder set, saved, not a viewer)? */
export function useWritable(): boolean {
  const s = useSync()
  return s.mode === 'disk' && !s.saveError && !s.conflict && s.who?.role !== 'viewer'
}

/** Admin for the records (cloud: the shared records; agent: this PC). */
export function useIsAdmin(): boolean {
  return useSync().who?.role === 'admin'
}

/** Admin on this PC (data folder), from the agent's roles.json. */
export function useIsPcAdmin(): boolean {
  return useSync().pc?.role === 'admin'
}

/** The agent's tools (installed, running, url), every 5 s while this page is visible. */
export function useAgentTools() {
  const connected = useSync().agent.kind === 'connected'
  return useQuery({
    queryKey: ['agent', 'tools'],
    queryFn: () => toolsService.agentTools(),
    enabled: connected,
    refetchInterval: 5000,
    refetchIntervalInBackground: false,
    staleTime: 2000,
  })
}
