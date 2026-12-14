import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toolsService, type ToolQuery } from '@/services'
import { invalidateRecords } from '@/lib/queryKeys'

export function useTools(q: ToolQuery) {
  return useQuery({ queryKey: ['tools', 'list', q], queryFn: () => toolsService.list(q) })
}

export function useTool(id: string) {
  return useQuery({ queryKey: ['tools', 'tool', id], queryFn: () => toolsService.get(id) })
}

/** Launch through the agent; the tool list is refetched either way (409 already_running → Open). */
export function useLaunchTool() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => toolsService.launch(id),
    onSuccess: () => invalidateRecords(client),
    onSettled: () => client.invalidateQueries({ queryKey: ['agent', 'tools'] }),
  })
}

export function useStopTool() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) => toolsService.stop(id),
    onSuccess: () => invalidateRecords(client),
    onSettled: () => client.invalidateQueries({ queryKey: ['agent', 'tools'] }),
  })
}

export function useSetToolHidden() {
  const client = useQueryClient()
  return useMutation({ mutationFn: ({ id, hidden }: { id: string; hidden: boolean }) => toolsService.setHidden(id, hidden), onSuccess: () => invalidateRecords(client) })
}

export function useRemoveTool() {
  const client = useQueryClient()
  return useMutation({ mutationFn: (id: string) => toolsService.remove(id), onSuccess: () => invalidateRecords(client) })
}

export function useRemovedBuiltIns() {
  return useQuery({ queryKey: ['tools', 'removedBuiltIns'], queryFn: () => toolsService.removedBuiltIns() })
}

export function useRestoreBuiltIns() {
  const client = useQueryClient()
  return useMutation({ mutationFn: () => toolsService.restoreBuiltIns(), onSuccess: () => invalidateRecords(client) })
}

export function useToggleQuickAccess() {
  const client = useQueryClient()
  return useMutation({ mutationFn: (id: string) => toolsService.toggleQuickAccess(id), onSuccess: () => invalidateRecords(client) })
}
