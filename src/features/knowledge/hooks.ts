import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { knowledgeService, type KnowledgePatch, type KnowledgeQuery, type NewKnowledgeEntry } from '@/services'
import { invalidateRecords } from '@/lib/queryKeys'

export function useKnowledge(q: KnowledgeQuery) {
  return useQuery({ queryKey: ['knowledge', 'list', q], queryFn: () => knowledgeService.list(q), placeholderData: keepPreviousData })
}

export function useKnowledgeCounts(q: Omit<KnowledgeQuery, 'type' | 'offset' | 'limit'>) {
  return useQuery({ queryKey: ['knowledge', 'counts', q], queryFn: () => knowledgeService.countByType(q), placeholderData: keepPreviousData })
}

export function useKnowledgeProducts() {
  return useQuery({ queryKey: ['knowledge', 'products'], queryFn: () => knowledgeService.listProducts() })
}

export function useKnowledgeEntry(id: string) {
  return useQuery({ queryKey: ['knowledge', 'entry', id], queryFn: () => knowledgeService.get(id) })
}

export function useCreateKnowledge() {
  const client = useQueryClient()
  return useMutation({ mutationFn: (input: NewKnowledgeEntry) => knowledgeService.create(input), onSuccess: () => invalidateRecords(client) })
}

export function useKnowledgeHistory(ids: string[]) {
  return useQuery({ queryKey: ['knowledge', 'history', ids], queryFn: () => knowledgeService.history(ids), enabled: ids.length > 0 })
}

/** Admin only (the service refuses anyone else). */
export function useDeleteKnowledge() {
  const client = useQueryClient()
  return useMutation({ mutationFn: (id: string) => knowledgeService.remove(id), onSuccess: () => invalidateRecords(client) })
}

export function useUpdateKnowledge(id: string) {
  const client = useQueryClient()
  return useMutation({ mutationFn: (patch: KnowledgePatch) => knowledgeService.update(id, patch), onSuccess: () => invalidateRecords(client) })
}
