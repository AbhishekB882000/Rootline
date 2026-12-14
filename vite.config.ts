import { readFileSync } from 'node:fs'
import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { toolLauncher } from './server/toolLauncher.ts'

export default defineConfig({
  plugins: [react(), tailwindcss(), toolLauncher()],
  // Always http://localhost:5173: the agent allows this origin, and a portal that moved to another
  // port would lose the agent's CORS allow-list. A busy port is an error, never a silent hop.
  server: { host: 'localhost', port: 5173, strictPort: true },
  preview: { host: 'localhost', port: 5173, strictPort: true },
  define: {
    // The one version number for the portal, the agent and the tools (src/config.ts APP_VERSION).
    __APP_VERSION__: JSON.stringify(readFileSync(new URL('./VERSION', import.meta.url), 'utf8').trim()),
  },
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
})
