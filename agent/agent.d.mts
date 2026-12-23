// Types for the parts of agent.mjs the Vite dev plugin (server/toolLauncher.ts) uses.
export interface InProcessAgent {
  /** 'started' = running inside this process; 'reused' = another agent already answers on the port. */
  state: 'started' | 'reused'
  port: number
  close(): Promise<void>
}

export const API_VERSION: number
export function agentVersion(dir?: string): string
export function startInProcess(): Promise<InProcessAgent>
/** config.json ports.portal, or 5173. */
export function localPortalPort(): Promise<number>
