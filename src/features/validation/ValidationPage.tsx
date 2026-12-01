import { Navigate, useParams } from 'react-router'
import { useSuite } from './hooks'
import { CaseDetail } from './CaseDetail'
import { ExecutionDetail } from './ExecutionDetail'
import { NotFound, PlanDetail } from './PlanDetail'
import { ValidationHome } from './ValidationHome'

/** Suites have no page of their own; they are sections of their plan. */
function SuiteRedirect({ id }: { id: string }) {
  const { data, isError } = useSuite(id)
  if (isError) return <NotFound what="Test suite" id={id} />
  return data ? <Navigate to={`/validation/${data.planId}`} replace /> : null
}

/** `/validation/:id` serves plans (tp-), suites (ts-), cases (tc-) and executions (te-). */
export default function ValidationPage() {
  const { id } = useParams()
  if (!id) return <ValidationHome />
  if (id.startsWith('tp-')) return <PlanDetail key={id} id={id} />
  if (id.startsWith('tc-')) return <CaseDetail key={id} id={id} />
  if (id.startsWith('te-')) return <ExecutionDetail key={id} id={id} />
  if (id.startsWith('ts-')) return <SuiteRedirect id={id} />
  return <NotFound what="Record" id={id} />
}
