import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { tasksService, type BlockInput, type NewTask, type TaskPatch, type TaskQuery } from '@/services'
import { invalidateRecords, queryKeys } from '@/lib/queryKeys'

export function useTasks(query: TaskQuery) {
  return useQuery({ queryKey: queryKeys.tasks(query), queryFn: () => tasksService.list(query), placeholderData: keepPreviousData })
}

export function useTaskViewCounts(query: TaskQuery) {
  const rest: TaskQuery = { ...query, view: undefined, offset: undefined, limit: undefined }
  return useQuery({ queryKey: queryKeys.taskCounts(rest), queryFn: () => tasksService.countByView(rest), placeholderData: keepPreviousData })
}

export function useTask(id: string) {
  return useQuery({ queryKey: queryKeys.task(id), queryFn: () => tasksService.get(id) })
}

export function useActiveTask() {
  return useQuery({ queryKey: queryKeys.activeTask, queryFn: () => tasksService.active() })
}

export function useTaskWeek() {
  return useQuery({ queryKey: queryKeys.taskWeek, queryFn: () => tasksService.weekSummary() })
}

/** Every task state change, as one typed operation so dialogs and rows share a single mutation. */
export type TaskOp =
  | { kind: 'start' | 'unblock' | 'complete' | 'reopen'; id: string }
  | { kind: 'pause'; id: string; note: string }
  /** Pause the active task with a note, then start another. */
  | { kind: 'switch'; fromId: string; note: string; toId: string }
  | { kind: 'block'; id: string; input: BlockInput }
  | { kind: 'logTime'; id: string; hours: number }

async function runTaskOp(op: TaskOp): Promise<unknown> {
  switch (op.kind) {
    case 'start':
      return tasksService.start(op.id)
    case 'unblock':
      return tasksService.unblock(op.id)
    case 'complete':
      return tasksService.complete(op.id)
    case 'reopen':
      return tasksService.reopen(op.id)
    case 'pause':
      return tasksService.pause(op.id, op.note)
    case 'switch':
      await tasksService.pause(op.fromId, op.note)
      return tasksService.start(op.toId)
    case 'block':
      return tasksService.block(op.id, op.input)
    case 'logTime':
      return tasksService.logTime(op.id, op.hours)
  }
}

export function useTaskOp() {
  const client = useQueryClient()
  return useMutation({ mutationFn: runTaskOp, onSettled: () => invalidateRecords(client) })
}

export function useCreateTask() {
  const client = useQueryClient()
  return useMutation({ mutationFn: (input: NewTask) => tasksService.create(input), onSuccess: () => invalidateRecords(client) })
}

export function useUpdateTask(id: string) {
  const client = useQueryClient()
  return useMutation({ mutationFn: (patch: TaskPatch) => tasksService.update(id, patch), onSuccess: () => invalidateRecords(client) })
}
