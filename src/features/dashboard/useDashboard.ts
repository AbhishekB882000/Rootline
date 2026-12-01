import { useQuery } from '@tanstack/react-query'
import { dashboardService } from '@/services'
import { queryKeys } from '@/lib/queryKeys'

export function useDashboard() {
  return useQuery({ queryKey: queryKeys.dashboard, queryFn: () => dashboardService.get(), refetchInterval: 60_000 })
}
