/**
 * Dev only: `npm run dev` runs the Rootline agent (agent/agent.mjs, decision D1) inside the Vite
 * process on 127.0.0.1:47800, with the same code the installed agent uses, or reuses an agent that
 * is already running (Rootline.bat starts one first). The portal talks to it through
 * src/services/agentClient.ts, never through an /api route on this server.
 */
import type { Plugin } from 'vite'
import { startInProcess } from '../agent/agent.mjs'

export function toolLauncher(): Plugin {
  return {
    name: 'rootline-dev-agent',
    apply: 'serve',
    configureServer(server) {
      startInProcess()
        .then((agent) => {
          console.log(`[rootline] agent ${agent.state === 'reused' ? 'already running' : 'started'} on http://127.0.0.1:${agent.port}`)
          server.httpServer?.once('close', () => void agent.close())
        })
        .catch((err: unknown) => console.warn(`[rootline] agent not started: ${err instanceof Error ? err.message : String(err)}`))
    },
  }
}
