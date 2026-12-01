import { Link } from 'react-router'
import { PageHeader } from '@/components/layout/PageHeader'

export default function NotFoundPage() {
  return (
    <>
      <PageHeader title="Page not found" meta="That route doesn't exist." />
      <Link to="/" className="text-sm font-medium text-accent-strong hover:underline">
        Back to Dashboard
      </Link>
    </>
  )
}
