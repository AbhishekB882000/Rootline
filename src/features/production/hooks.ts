import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ProductionCaseStatus } from '@/types'
import { productionService, type ProductionCasePatch, type ProductionQuery } from '@/services'
import { invalidateRecords } from '@/lib/queryKeys'

export function useProductionCases(q: ProductionQuery) {
  return useQuery({ queryKey: ['production', 'list', q], queryFn: () => productionService.list(q), placeholderData: keepPreviousData })
}

export function useProductionCase(id: string) {
  return useQuery({ queryKey: ['production', 'case', id], queryFn: () => productionService.get(id) })
}

export function useProductionMutations(id: string) {
  const client = useQueryClient()
  const onSuccess = () => invalidateRecords(client)
  return {
    setStatus: useMutation({ mutationFn: ({ to, note }: { to: ProductionCaseStatus; note: string }) => productionService.setStatus(id, to, note), onSuccess }),
    update: useMutation({ mutationFn: (patch: ProductionCasePatch) => productionService.update(id, patch), onSuccess }),
    logFailures: useMutation({ mutationFn: ({ failed, tested }: { failed: number; tested: number }) => productionService.logFailures(id, failed, tested), onSuccess }),
  }
}
