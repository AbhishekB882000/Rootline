import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { RouterProvider } from 'react-router/dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ThemeProvider } from '@/theme/ThemeProvider'
import { router } from '@/app/router'
import { initStore, refreshIfChanged, setOnRecordsReplaced } from '@/services/storeSync'
import './index.css'

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 30_000, refetchOnWindowFocus: false } },
})

// Records come from this PC's disk through the agent: load them (or go read-only) before the first render.
setOnRecordsReplaced(() => void queryClient.invalidateQueries())
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') void refreshIfChanged()
})
const rootEl = document.getElementById('root')!
rootEl.textContent = 'Loading Rootline…'
await initStore()
rootEl.textContent = ''

createRoot(rootEl).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <RouterProvider router={router} />
      </ThemeProvider>
    </QueryClientProvider>
  </StrictMode>,
)
