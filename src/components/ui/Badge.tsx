import type { ReactNode } from 'react'
import { cn } from '@/lib/cn'
import { toneSoft, type Tone } from './tone'

interface BadgeProps {
  tone?: Tone
  children: ReactNode
  className?: string
  title?: string
}

/** Pill badge: light tone background, darker tone text. */
export function Badge({ tone = 'neutral', children, className, title }: BadgeProps) {
  return (
    <span
      title={title}
      className={cn('inline-flex h-[18px] shrink-0 items-center whitespace-nowrap rounded-full px-2 text-2xs font-semibold', toneSoft[tone], className)}
    >
      {children}
    </span>
  )
}
