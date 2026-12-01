import { useParams, useSearchParams } from 'react-router'
import { TaskDetail } from './TaskDetail'
import { TaskFormDialog } from './TaskFormDialog'
import { TaskList } from './TaskList'

/** `/tasks` → list, `/tasks/:id` → detail. `?new=1` opens the create dialog (used by Quick Create). */
export default function TasksPage() {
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
      {id ? <TaskDetail key={id} id={id} /> : <TaskList onCreate={() => setCreating(true)} />}
      {creating && <TaskFormDialog onClose={() => setCreating(false)} />}
    </>
  )
}
