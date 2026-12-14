import { readFileSync } from 'node:fs'
import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { toolLauncher } from './server/toolLauncher'

export default defineConfig({
  plugins: [react(), tailwindcss(), toolLauncher()],
  // Default display name on a new PC (see CURRENT_USER in src/services/db.ts).
  define: {
    __OS_USER__: JSON.stringify(process.env.USERNAME ?? process.env.USER ?? ''),
    // The one version number for the portal, the agent and the tools (src/config.ts APP_VERSION).
    __APP_VERSION__: JSON.stringify(readFileSync(new URL('./VERSION', import.meta.url), 'utf8').trim()),
  },
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
})
