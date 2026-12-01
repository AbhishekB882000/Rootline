import { useParams, useSearchParams } from 'react-router'
import { KnowledgeDetail } from './KnowledgeDetail'
import { KnowledgeFormDialog } from './KnowledgeFormDialog'
import { KnowledgeList } from './KnowledgeList'

/** `/knowledge` → searchable list, `/knowledge/:id` → entry. `?new=1` opens the create form. */
export default function KnowledgePage() {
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
      {id ? <KnowledgeDetail key={id} id={id} /> : <KnowledgeList onCreate={() => setCreating(true)} />}
      {creating && <KnowledgeFormDialog onClose={() => setCreating(false)} />}
    </>
  )
}
