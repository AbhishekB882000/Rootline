/**
 * Dev only: `npm run dev` runs the Rootline agent (agent/agent.mjs, decision D1) inside the Vite
 * process on 127.0.0.1:47800 with the same code the installed agent uses, or reuses an agent that
 * is already running (Rootline.bat starts one first).
 *
 * Legacy, removed in Phase 4 when the portal calls the agent through agentClient:
 * local tool launcher: `POST /api/tools/launch` on the Vite dev/preview server.
 *
 * A browser page can't start programs, but the portal always runs from a local
 * Vite server (Rootline.bat), which can. Each request starts a tool's launcher
 * in its own console window.
 *
 * Guard rails, because anything on this PC can reach localhost:
 * - same-origin JSON requests only (blocks other websites and plain form posts);
 * - the launcher must be an existing .bat/.cmd/.exe inside an allowed root:
 *   the project folder, plus any folders in ROOTLINE_LAUNCH_ROOTS (separated by ";").
 */
import { spawn } from 'node:child_process'
import { readdir, stat } from 'node:fs/promises'
import type { IncomingMessage, ServerResponse } from 'node:http'
import path from 'node:path'
import type { Connect, Plugin } from 'vite'
import { startInProcess } from '../agent/agent.mjs'

export const LAUNCH_ENDPOINT = '/api/tools/launch'

const LAUNCHABLE = new Set(['.bat', '.cmd', '.exe'])
const MAX_BODY_BYTES = 8 * 1024

export interface LaunchRequest {
  launcher: string
  /** Folder a relative launcher is resolved against (the tool's location). */
  location?: string
}

export interface LaunchResponse {
  path: string
  pid?: number
}

class LaunchError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message)
  }
}

export function toolLauncher(): Plugin {
  let roots: string[] = []
  return {
    name: 'rootline-tool-launcher',
    configResolved(config) {
      const extra = (process.env.ROOTLINE_LAUNCH_ROOTS ?? '').split(';').map((p) => p.trim()).filter(Boolean)
      roots = [config.root, ...extra].map((p) => path.resolve(p))
    },
    configureServer(server) {
      server.middlewares.use(LAUNCH_ENDPOINT, handler(() => roots))
      startInProcess()
        .then((agent) => {
          console.log(`[rootline] agent ${agent.state === 'reused' ? 'already running' : 'started'} on http://127.0.0.1:${agent.port}`)
          server.httpServer?.once('close', () => void agent.close())
        })
        .catch((err: unknown) => console.warn(`[rootline] agent not started: ${err instanceof Error ? err.message : String(err)}`))
    },
    configurePreviewServer(server) {
      server.middlewares.use(LAUNCH_ENDPOINT, handler(() => roots))
    },
  }
}

function handler(getRoots: () => string[]): Connect.NextHandleFunction {
  return (req, res) => {
    launch(req, getRoots())
      .then((result) => send(res, 200, result))
      .catch((err: unknown) => {
        if (err instanceof LaunchError) send(res, err.status, { error: err.message })
        else send(res, 500, { error: err instanceof Error ? err.message : 'Launch failed' })
      })
  }
}

async function launch(req: IncomingMessage, roots: string[]): Promise<LaunchResponse> {
  if (req.method !== 'POST') throw new LaunchError(405, 'Use POST')
  assertSameOrigin(req)
  if (!req.headers['content-type']?.startsWith('application/json')) throw new LaunchError(415, 'Expected JSON')
  if (process.platform !== 'win32') throw new LaunchError(501, 'Launching tools is only supported on Windows')

  const body = parseBody(await readBody(req))
  const target = resolveLauncher(body, roots[0])
  if (!LAUNCHABLE.has(path.extname(target).toLowerCase())) {
    throw new LaunchError(400, `Only ${[...LAUNCHABLE].join(', ')} launchers can be started from the portal`)
  }
  if (!roots.some((root) => isInside(target, root))) {
    throw new LaunchError(403, `${target} is outside the allowed folders (${roots.join(', ')}). Add its folder to ROOTLINE_LAUNCH_ROOTS to allow it.`)
  }
  const info = await stat(target).catch(() => undefined)
  if (!info?.isFile()) throw new LaunchError(404, await notFoundMessage(target))

  const pid = await start(target)
  console.log(`[rootline] launched ${target}${pid ? ` (pid ${pid})` : ''}`)
  return { path: target, pid }
}

function assertSameOrigin(req: IncomingMessage): void {
  const origin = req.headers.origin
  if (!origin) return // same-origin fetches without Origin are still JSON-gated above
  let host: string
  try {
    host = new URL(origin).host
  } catch {
    throw new LaunchError(403, 'Bad origin')
  }
  if (host !== req.headers.host) throw new LaunchError(403, 'Cross-origin launch requests are not allowed')
}

function readBody(req: IncomingMessage): Promise<string> {
  return new Promise((resolve, reject) => {
    let size = 0
    const chunks: Buffer[] = []
    req.on('data', (chunk: Buffer) => {
      size += chunk.length
      if (size > MAX_BODY_BYTES) {
        reject(new LaunchError(413, 'Request too large'))
        req.destroy()
        return
      }
      chunks.push(chunk)
    })
    req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')))
    req.on('error', reject)
  })
}

function parseBody(raw: string): LaunchRequest {
  let value: unknown
  try {
    value = JSON.parse(raw)
  } catch {
    throw new LaunchError(400, 'Invalid JSON')
  }
  if (typeof value !== 'object' || value === null) throw new LaunchError(400, 'Invalid request')
  const { launcher, location } = value as Record<string, unknown>
  if (typeof launcher !== 'string' || !launcher.trim()) throw new LaunchError(400, 'This tool has no launcher set')
  if (location !== undefined && typeof location !== 'string') throw new LaunchError(400, 'Invalid location')
  return { launcher: launcher.trim(), location: location?.trim() }
}

/**
 * Absolute launcher as-is; a bare file name is looked up in the tool's location folder.
 * A relative location (e.g. Test_Automation\Bluetooth) is taken from the project folder.
 */
function resolveLauncher({ launcher, location }: LaunchRequest, projectRoot: string): string {
  const unquoted = launcher.replace(/^"(.*)"$/, '$1')
  if (path.isAbsolute(unquoted)) return path.resolve(unquoted)
  const base = location?.replace(/^"(.*)"$/, '$1')
  if (!base) throw new LaunchError(400, 'Launcher is a relative path; set the tool location to its folder or use a full path')
  return path.resolve(projectRoot, base, unquoted)
}

/** Names the missing file and suggests launchers that do exist in that folder. */
async function notFoundMessage(target: string): Promise<string> {
  const entries = await readdir(path.dirname(target)).catch(() => undefined)
  if (!entries) return `Folder not found: ${path.dirname(target)}. Check the tool's Location.`
  const candidates = entries.filter((name) => LAUNCHABLE.has(path.extname(name).toLowerCase()))
  const hint = candidates.length ? ` Did you mean ${candidates.join(' or ')}?` : ''
  return `${path.basename(target)} not found in ${path.dirname(target)}.${hint} Edit the tool's Launcher.`
}

function isInside(target: string, root: string): boolean {
  const rel = path.relative(root.toLowerCase(), target.toLowerCase())
  return rel !== '' && !rel.startsWith('..') && !path.isAbsolute(rel)
}

/** Starts the launcher detached in its own console window, working directory = its folder. */
function start(target: string): Promise<number | undefined> {
  const isScript = path.extname(target).toLowerCase() !== '.exe'
  // .bat/.cmd can't be spawned directly (Node refuses since CVE-2024-27980); run them via cmd.
  // cmd /s /c ""path"" keeps the path whole when the folder has spaces, ( ) or & in its name.
  const child = isScript
    ? spawn('cmd.exe', ['/d', '/s', '/c', `""${target}""`], { cwd: path.dirname(target), detached: true, stdio: 'ignore', windowsVerbatimArguments: true })
    : spawn(target, [], { cwd: path.dirname(target), detached: true, stdio: 'ignore' })
  return new Promise((resolve, reject) => {
    child.once('error', (err) => reject(new LaunchError(500, `Could not start ${target}: ${err.message}`)))
    child.once('spawn', () => {
      child.unref()
      resolve(child.pid)
    })
  })
}

function send(res: ServerResponse, status: number, body: object): void {
  res.statusCode = status
  res.setHeader('Content-Type', 'application/json')
  res.setHeader('Cache-Control', 'no-store')
  res.end(JSON.stringify(body))
}
