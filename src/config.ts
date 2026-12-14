/**
 * The portal's constants. Services take these from here and nowhere else (Phase 1, Task 1.6).
 *
 * Values come from the build: `VITE_*` variables (see .env.example) and `__APP_VERSION__`
 * (vite.config.ts reads the root VERSION file). Scripts run with tsx outside Vite, where
 * neither exists, so every read has a fallback.
 */

declare const __APP_VERSION__: string | undefined

type Env = Partial<Record<'VITE_LOCAL_AGENT_URL' | 'VITE_DEPLOY_MODE' | 'VITE_MIN_AGENT_VERSION', string>>
const env: Env = (import.meta as { env?: Env }).env ?? {}

/** The portal's version, e.g. `1.0.0-rc.1`. */
export const APP_VERSION: string = typeof __APP_VERSION__ === 'string' ? __APP_VERSION__ : '0.0.0-dev'

/**
 * `hosted`: the build served from the shared URL, which reaches tools and records through the
 * local agent only. `local`: the same build served by `serve.mjs` on the engineer's PC.
 */
export type DeployMode = 'hosted' | 'local'
export const DEPLOY_MODE: DeployMode = env.VITE_DEPLOY_MODE === 'local' ? 'local' : 'hosted'

/** The Rootline agent on this PC: the portal's only local API (D1). */
export const AGENT_URL: string = (env.VITE_LOCAL_AGENT_URL || 'http://127.0.0.1:47800').replace(/\/+$/, '')

/** The agent API version this portal speaks. An agent reporting an older one must be updated. */
export const MIN_AGENT_API = 1

/** The oldest agent release this portal works with. */
export const MIN_AGENT_VERSION: string = env.VITE_MIN_AGENT_VERSION || '1.0.0-rc.1'

/** Every localStorage key the portal uses, in one place. */
export const STORAGE_KEYS = {
  db: 'rootline.db.v1',
  builtInToolsRemoved: 'rootline.builtInTools.removed',
  builtInToolsHiddenApplied: 'rootline.builtInTools.hiddenApplied',
  bundledWorkbook: 'rootline.bundled.acCharger',
  user: 'rootline.user',
  theme: 'rootline.theme',
  sidebar: 'rootline.sidebar',
  savedIssueFilters: 'rootline.issues.savedFilters',
} as const

export type StorageKey = (typeof STORAGE_KEYS)[keyof typeof STORAGE_KEYS]
