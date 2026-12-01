import { useCallback } from 'react'
import { useSearchParams } from 'react-router'

/**
 * Small helper for list pages whose filters live in the URL (shareable, survive refresh).
 * Any change other than `page` resets to page 1.
 */
export function useUrlParams() {
  const [params, setParams] = useSearchParams()

  const get = useCallback((key: string) => params.get(key) ?? '', [params])
  const list = useCallback(<T extends string>(key: string) => (params.get(key)?.split(',').filter(Boolean) ?? []) as T[], [params])
  const page = Math.max(1, Number(params.get('page')) || 1)

  const set = useCallback(
    (patch: Record<string, string | string[]>) =>
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          for (const [k, raw] of Object.entries(patch)) {
            const v = Array.isArray(raw) ? raw.join(',') : raw
            if (v) next.set(k, v)
            else next.delete(k)
          }
          if (!('page' in patch)) next.delete('page')
          return next
        },
        { replace: true },
      ),
    [setParams],
  )

  const clear = useCallback((keep: string[] = []) => setParams((prev) => {
    const next = new URLSearchParams()
    for (const k of keep) {
      const v = prev.get(k)
      if (v) next.set(k, v)
    }
    return next
  }, { replace: true }), [setParams])

  return { params, get, list, page, set, clear }
}
