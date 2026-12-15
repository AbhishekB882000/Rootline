/**
 * The portal's constants. Services take these from here and nowhere else (Phase 1, Task 1.6).
 *
 * Values come from the build: `VITE_*` variables (see .env.example) and `__APP_VERSION__`
 * (vite.config.ts reads the root VERSION file). Scripts run with tsx outside Vite, where
 * neither exists, so every read has a fallback.
 */

declare const __APP_VERSION__: string | undefined

type Env = Partial<Record<'VITE_LOCAL_AGENT_URL' | 'VITE_DEPLOY_MODE' | 'VITE_MIN_AGENT_VERSION' | 'VITE_AGENT_DOWNLOAD_URL' | 'VITE_RECORDS', string>>
// `import.meta.env` written out in full, so Vite (build) and Vitest (vi.stubEnv) both replace it;
// under tsx it is undefined.
const meta = import.meta.env as (Env & { PROD?: boolean }) | undefined
const env: Env = meta ?? {}
const PROD_BUILD = meta?.PROD === true

/** The portal's version, e.g. `1.0.0-rc.1`. */
export const APP_VERSION: string = typeof __APP_VERSION__ === 'string' ? __APP_VERSION__ : '0.0.0-dev'

/**
 * `hosted`: the build served from the shared URL (Cloudflare): shared records online, tools through
 * the agent on each PC. `local`: the same build served by `serve.mjs` on the engineer's PC.
 */
export type DeployMode = 'hosted' | 'local'
export const DEPLOY_MODE: DeployMode = env.VITE_DEPLOY_MODE === 'local' ? 'local' : 'hosted'

/**
 * Where records are kept. `cloud`: the shared records of the hosted portal (/api/v1, a Durable
 * Object behind the Cloudflare Access login), the same for everyone. `agent`: this PC's data folder
 * through the agent ({dataRoot}\portal\db.json): the local portal, and `npm run dev`.
 * VITE_RECORDS overrides; otherwise a production hosted build uses cloud.
 */
export type RecordsMode = 'cloud' | 'agent'
export const RECORDS_MODE: RecordsMode =
  env.VITE_RECORDS === 'cloud' ? 'cloud' : env.VITE_RECORDS === 'agent' ? 'agent' : PROD_BUILD && DEPLOY_MODE === 'hosted' ? 'cloud' : 'agent'

/** The shared records API, on the hosted portal's own origin. */
export const RECORDS_API = '/api/v1'

/** The Rootline agent on this PC: the portal's only local API (D1). */
export const AGENT_URL: string = (env.VITE_LOCAL_AGENT_URL || 'http://127.0.0.1:47800').replace(/\/+$/, '')

/** The agent API version this portal speaks. An agent reporting an older one must be updated. */
export const MIN_AGENT_API = 1

/** The oldest agent release this portal works with. */
export const MIN_AGENT_VERSION: string = env.VITE_MIN_AGENT_VERSION || '1.0.0-rc.1'

/**
 * The agent installer link. A GitHub releases page (https://github.com/<owner>/<repo>/releases)
 * becomes the direct download of the installer of this portal's own version, so the portal and the
 * agent it hands out always match; any other URL is used as given. Empty = no link.
 */
export function installerUrl(url: string, version: string): string {
  const page = /^(https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/releases)\/?$/.exec(url.trim())
  if (!page || version === '0.0.0-dev') return url.trim()
  return `${page[1]}/download/v${version}/Rootline-Setup-${version}.exe`
}

export const AGENT_DOWNLOAD_URL: string = installerUrl(env.VITE_AGENT_DOWNLOAD_URL || '', APP_VERSION)

/** Every localStorage key the portal uses, in one place. */
export const STORAGE_KEYS = {
  /** Records as they were kept before 1.0 (browser storage). Read once for the migration to disk. */
  db: 'rootline.db.v1',
  /** Read-only copy of the records last loaded from disk, shown while the agent is unreachable. */
  dbCache: 'rootline.db.cache.v1',
  /** This browser's pairing token for the agent. */
  agent: 'rootline.agent.v1',
  /** The last two sessions (metadata only), see lib/sessionHistory.ts. */
  sessions: 'rootline.sessions.v1',
  builtInToolsRemoved: 'rootline.builtInTools.removed',
  builtInToolsHiddenApplied: 'rootline.builtInTools.hiddenApplied',
  bundledWorkbook: 'rootline.bundled.acCharger',
  /** Display name shown in the user menu (the actor on records is always the Windows user). */
  user: 'rootline.user',
  theme: 'rootline.theme',
  sidebar: 'rootline.sidebar',
  savedIssueFilters: 'rootline.issues.savedFilters',
} as const

export type StorageKey = (typeof STORAGE_KEYS)[keyof typeof STORAGE_KEYS]
