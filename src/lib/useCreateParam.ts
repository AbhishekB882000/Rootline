import { useCallback } from 'react'
import { useSearchParams } from 'react-router'

/** `?new=1` opens a page's create dialog, so Quick Create (Ctrl+K) can link straight to it. */
export function useCreateParam(): [boolean, (open: boolean) => void] {
  const [params, setParams] = useSearchParams()
  const setOpen = useCallback(
    (open: boolean) =>
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          if (open) next.set('new', '1')
          else next.delete('new')
          return next
        },
        { replace: true },
      ),
    [setParams],
  )
  return [params.get('new') === '1', setOpen]
}
