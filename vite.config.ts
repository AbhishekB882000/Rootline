import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { toolLauncher } from './server/toolLauncher'

export default defineConfig({
  plugins: [react(), tailwindcss(), toolLauncher()],
  // Default display name on a new PC (see CURRENT_USER in src/services/db.ts).
  define: { __OS_USER__: JSON.stringify(process.env.USERNAME ?? process.env.USER ?? '') },
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
})
