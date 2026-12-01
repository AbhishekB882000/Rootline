import { useParams } from 'react-router'
import { useCreateParam } from '@/lib/useCreateParam'
import { NewProductionCaseDialog } from './NewProductionCaseDialog'
import { ProductionDetail } from './ProductionDetail'
import { ProductionList } from './ProductionList'

export default function ProductionPage() {
  const { id } = useParams()
  const [creating, setCreating] = useCreateParam()
  return (
    <>
      {id ? <ProductionDetail key={id} id={id} /> : <ProductionList onCreate={() => setCreating(true)} />}
      {creating && <NewProductionCaseDialog onClose={() => setCreating(false)} />}
    </>
  )
}
