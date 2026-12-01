import { useParams } from 'react-router'
import { useCreateParam } from '@/lib/useCreateParam'
import { FieldDetail } from './FieldDetail'
import { FieldList } from './FieldList'
import { NewFieldCaseDialog } from './NewFieldCaseDialog'

export default function FieldPage() {
  const { id } = useParams()
  const [creating, setCreating] = useCreateParam()
  return (
    <>
      {id ? <FieldDetail key={id} id={id} /> : <FieldList onCreate={() => setCreating(true)} />}
      {creating && <NewFieldCaseDialog onClose={() => setCreating(false)} />}
    </>
  )
}
