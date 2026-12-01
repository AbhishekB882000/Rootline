import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { FieldCaseStatus } from '@/types'
import { fieldService, type FieldCasePatch, type FieldQuery } from '@/services'
import { invalidateRecords } from '@/lib/queryKeys'

export function useFieldCases(q: FieldQuery) {
  return useQuery({ queryKey: ['field', 'list', q], queryFn: () => fieldService.list(q), placeholderData: keepPreviousData })
}

export function useFieldCase(id: string) {
  return useQuery({ queryKey: ['field', 'case', id], queryFn: () => fieldService.get(id) })
}

export function useFieldMutations(id: string) {
  const client = useQueryClient()
  const onSuccess = () => invalidateRecords(client)
  return {
    setStatus: useMutation({ mutationFn: ({ to, note }: { to: FieldCaseStatus; note: string }) => fieldService.setStatus(id, to, note), onSuccess }),
    update: useMutation({ mutationFn: (patch: FieldCasePatch) => fieldService.update(id, patch), onSuccess }),
    addStep: useMutation({ mutationFn: (text: string) => fieldService.addInvestigationStep(id, text), onSuccess }),
    addAction: useMutation({ mutationFn: ({ text, owner }: { text: string; owner: string }) => fieldService.addPendingAction(id, text, owner), onSuccess }),
    toggleAction: useMutation({ mutationFn: (actionId: string) => fieldService.togglePendingAction(id, actionId), onSuccess }),
  }
}
