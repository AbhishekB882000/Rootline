import { readFileSync } from 'node:fs'
import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { localPortalPort } from './agent/agent.mjs'
import { toolLauncher } from './server/toolLauncher.ts'

export default defineConfig(async () => ({
  plugins: [react(), tailwindcss(), toolLauncher()],
  // http://localhost on ports.portal (config.json; 5173 when not set): the one port the agent allows
  // for the local portal [AUDIT B1]. A busy port is an error, never a silent hop to another port.
  server: { host: 'localhost', port: await localPortalPort(), strictPort: true },
  preview: { host: 'localhost', port: await localPortalPort(), strictPort: true },
  define: {
    // The one version number for the portal, the agent and the tools (src/config.ts APP_VERSION).
    __APP_VERSION__: JSON.stringify(readFileSync(new URL('./VERSION', import.meta.url), 'utf8').trim()),
  },
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
}))
