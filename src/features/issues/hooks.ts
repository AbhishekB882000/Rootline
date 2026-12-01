import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { IssueStatus } from '@/types'
import { issuesService, knowledgeService, productsService, type IssueQuery, type NewIssue, type NewKnowledgeEntry } from '@/services'
import { invalidateRecords, queryKeys } from '@/lib/queryKeys'

export function useIssues(query: IssueQuery) {
  return useQuery({ queryKey: queryKeys.issues(query), queryFn: () => issuesService.list(query), placeholderData: keepPreviousData })
}

export function useIssueSourceCounts(query: IssueQuery) {
  const rest: IssueQuery = { ...query, source: undefined, offset: undefined, limit: undefined }
  return useQuery({ queryKey: ['issues', 'counts', rest], queryFn: () => issuesService.countBySource(rest), placeholderData: keepPreviousData })
}

export function useIssue(id: string) {
  return useQuery({ queryKey: queryKeys.issue(id), queryFn: () => issuesService.get(id) })
}

export function useChargerModels() {
  return useQuery({ queryKey: queryKeys.chargerModels, queryFn: () => productsService.listModels() })
}

export function useOwners() {
  return useQuery({ queryKey: queryKeys.owners, queryFn: () => productsService.listOwners() })
}

export function useChangeIssueStatus(id: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ to, note }: { to: IssueStatus; note?: string }) => issuesService.changeStatus(id, to, note),
    onSuccess: () => invalidateRecords(client),
  })
}

export function useUpdateIssue(id: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (patch: Parameters<typeof issuesService.update>[1]) => issuesService.update(id, patch),
    onSuccess: () => invalidateRecords(client),
  })
}

export function useToggleIssueAction(id: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (actionId: string) => issuesService.toggleAction(id, actionId),
    onSuccess: () => invalidateRecords(client),
  })
}

export function useCreateIssue() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (input: NewIssue) => issuesService.create(input),
    onSuccess: () => invalidateRecords(client),
  })
}

export function useCreateKnowledgeEntry() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (input: NewKnowledgeEntry) => knowledgeService.create(input),
    onSuccess: () => invalidateRecords(client),
  })
}
