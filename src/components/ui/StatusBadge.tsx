import { Badge } from './Badge'
import type { BadgeSpec } from './badges'

/** Renders a value through one of the shared badge maps in badges.ts. */
export function SpecBadge({ spec, className }: { spec: BadgeSpec; className?: string }) {
  return (
    <Badge tone={spec.tone} className={className}>
      {spec.label}
    </Badge>
  )
}
