import { useParams, useSearchParams } from 'react-router'
import { IssueDetail } from './IssueDetail'
import { IssueList } from './IssueList'
import { NewIssueDialog } from './NewIssueDialog'

/** `/issues` → list, `/issues/:id` → detail. `?new=1` opens the create dialog (used by Quick Create). */
export default function IssuesPage() {
  const { id } = useParams()
  const [params, setParams] = useSearchParams()
  const creating = params.get('new') === '1'

  const setCreating = (open: boolean) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev)
        if (open) next.set('new', '1')
        else next.delete('new')
        return next
      },
      { replace: true },
    )

  return (
    <>
      {id ? <IssueDetail key={id} id={id} /> : <IssueList onCreate={() => setCreating(true)} />}
      {creating && <NewIssueDialog onClose={() => setCreating(false)} />}
    </>
  )
}
