import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ParsedWorkbook } from '@/types'
import {
  productsService,
  validationExcelService,
  validationService,
  type CaseQuery,
  type ExecutionSearchQuery,
  type NewTestCase,
  type NewTestPlan,
  type RecordExecutionInput,
  type TestPlanEdit,
  type TestSuiteEdit,
  type ValidationTarget,
} from '@/services'
import { downloadFile } from '@/lib/download'
import { invalidateRecords, queryKeys } from '@/lib/queryKeys'

const key = {
  plans: ['validation', 'plans'] as const,
  plan: (id: string) => ['validation', 'plan', id] as const,
  case: (id: string) => ['validation', 'case', id] as const,
  execution: (id: string) => ['validation', 'execution', id] as const,
  cases: (q: CaseQuery) => ['validation', 'cases', q] as const,
  executions: (q: ExecutionSearchQuery) => ['validation', 'executions', q] as const,
}

export function usePlanSummaries() {
  return useQuery({ queryKey: key.plans, queryFn: () => validationService.listPlanSummaries() })
}

export function usePlanDetail(id: string) {
  return useQuery({ queryKey: key.plan(id), queryFn: () => validationService.getPlanDetail(id) })
}

export function useCaseDetail(id: string) {
  return useQuery({ queryKey: key.case(id), queryFn: () => validationService.getCaseDetail(id) })
}

export function useExecution(id: string) {
  return useQuery({ queryKey: key.execution(id), queryFn: () => validationService.getExecution(id) })
}

export function useSuite(id: string) {
  return useQuery({ queryKey: ['validation', 'suite', id], queryFn: () => validationService.getSuite(id) })
}

export function useSuites(planId?: string) {
  return useQuery({ queryKey: ['validation', 'suites', planId], queryFn: () => validationService.listSuites(planId) })
}

export function useCaseLibrary(q: CaseQuery) {
  return useQuery({ queryKey: key.cases(q), queryFn: () => validationService.searchCases(q), placeholderData: keepPreviousData })
}

export function useExecutionLog(q: ExecutionSearchQuery) {
  return useQuery({ queryKey: key.executions(q), queryFn: () => validationService.searchExecutions(q), placeholderData: keepPreviousData })
}

export function useModels() {
  return useQuery({ queryKey: queryKeys.chargerModels, queryFn: () => productsService.listModels() })
}

export function useRecordExecution() {
  const client = useQueryClient()
  return useMutation({ mutationFn: (input: RecordExecutionInput) => validationService.recordExecution(input), onSuccess: () => invalidateRecords(client) })
}

export function useValidationMutations() {
  const client = useQueryClient()
  const onSuccess = () => invalidateRecords(client)
  return {
    createPlan: useMutation({ mutationFn: (input: NewTestPlan) => validationService.createPlan(input), onSuccess }),
    setPlanStatus: useMutation({
      mutationFn: ({ planId, to }: { planId: string; to: 'active' | 'archived' | 'draft' }) => validationService.setPlanStatus(planId, to),
      onSuccess,
    }),
    createSuite: useMutation({
      mutationFn: ({ planId, ...input }: { planId: string } & TestSuiteEdit) => validationService.createSuite(planId, input),
      onSuccess,
    }),
    createCase: useMutation({ mutationFn: ({ suiteId, input }: { suiteId: string; input: NewTestCase }) => validationService.createCase(suiteId, input), onSuccess }),
    updatePlan: useMutation({ mutationFn: ({ planId, patch }: { planId: string; patch: TestPlanEdit }) => validationService.updatePlan(planId, patch), onSuccess }),
    updateSuite: useMutation({ mutationFn: ({ suiteId, patch }: { suiteId: string; patch: TestSuiteEdit }) => validationService.updateSuite(suiteId, patch), onSuccess }),
    updateCase: useMutation({ mutationFn: ({ caseId, patch }: { caseId: string; patch: NewTestCase }) => validationService.updateCase(caseId, patch), onSuccess }),
    answerQuestion: useMutation({
      mutationFn: ({ planId, questionId, answer }: { planId: string; questionId: string; answer: string }) => validationService.answerQuestion(planId, questionId, answer),
      onSuccess,
    }),
  }
}

export function useReadWorkbook() {
  return useMutation({ mutationFn: async (file: File) => validationExcelService.read(await file.arrayBuffer(), file.name) })
}

export function useImportPreview(fileName: string, workbook: ParsedWorkbook, planId?: string) {
  return useQuery({ queryKey: ['validation', 'import-preview', fileName, planId], queryFn: () => validationExcelService.preview(workbook, planId), gcTime: 0 })
}

export function useImportWorkbook() {
  const client = useQueryClient()
  return useMutation({ mutationFn: validationExcelService.importWorkbook, onSuccess: () => invalidateRecords(client) })
}

export function useExportPlan() {
  return useMutation({
    mutationFn: (planId: string) => validationExcelService.exportPlan(planId),
    onSuccess: ({ data, fileName }) => downloadFile(data, fileName, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
  })
}

export function useDeleteImpact(target: ValidationTarget) {
  return useQuery({ queryKey: ['validation', 'delete-impact', target], queryFn: () => validationService.deleteImpact(target), gcTime: 0 })
}

/** `leave` runs before the refetch, so a page showing the deleted record never flashes "not found". */
export function useDeleteRecord(leave: () => void) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (target: ValidationTarget) => validationService.deleteRecord(target),
    onSuccess: () => {
      leave()
      return invalidateRecords(client)
    },
  })
}

export function useSignOff(planId: string) {
  const client = useQueryClient()
  return useMutation({ mutationFn: (note: string) => validationService.signOff(planId, note), onSuccess: () => invalidateRecords(client) })
}
