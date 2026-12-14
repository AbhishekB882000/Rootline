// HTTP plumbing (P3 §3.2): Host check, Origin allow-list and CORS, the Private Network Access
// preflight, JSON-only bodies with a size limit, and {error, message, fix} error bodies.
import { AgentError } from './util.mjs'

export const BODY_LIMIT = 1024 * 1024
export const DB_BODY_LIMIT = 10 * 1024 * 1024

export const PREFLIGHT_HEADERS = Object.freeze({
  'Access-Control-Allow-Methods': 'GET, POST, PUT',
  'Access-Control-Allow-Headers': 'Content-Type, X-Rootline-Token, If-Match',
  'Access-Control-Allow-Private-Network': 'true',
  'Access-Control-Max-Age': '600',
})

export function send(res, status, body, headers = {}) {
  if (res.headersSent) return
  const data = body === undefined ? '' : Buffer.isBuffer(body) ? body : JSON.stringify(body)
  res.writeHead(status, { 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', ...(data ? { 'Content-Type': 'application/json; charset=utf-8' } : {}), ...headers })
  res.end(data)
}

/**
 * The body as text. Over `limit`: the rest is read and dropped (so the client gets the 413 instead
 * of a reset connection), up to 4 x limit; past that the connection is closed.
 */
export function readBody(req, limit) {
  const tooLarge = () => new AgentError(413, 'too_large', `The request is larger than ${Math.round(limit / 1024)} KB.`, 'Send less data.')
  return new Promise((resolve, reject) => {
    let size = 0
    let over = Number(req.headers['content-length']) > limit
    const chunks = []
    req.on('data', (c) => {
      size += c.length
      if (size > limit) over = true
      if (over) {
        chunks.length = 0
        if (size > 4 * limit) {
          reject(tooLarge())
          req.destroy()
        }
        return
      }
      chunks.push(c)
    })
    req.on('end', () => (over ? reject(tooLarge()) : resolve(Buffer.concat(chunks).toString('utf8'))))
    req.on('error', reject)
  })
}

/**
 * @param {{ port: () => number, origins: () => string[], onRefusedOrigin: (origin: string) => void,
 *   route: (req, ctx) => Promise<{status?: number, body?: unknown, headers?: object}> }} opts
 */
export function createHandler({ port, origins, onRefusedOrigin, route, log = console.error }) {
  return async function handle(req, res) {
    const cors = {}
    try {
      const host = String(req.headers.host ?? '').toLowerCase()
      const p = port()
      if (host !== `127.0.0.1:${p}` && host !== `localhost:${p}`) {
        // DNS rebinding: a page on evil.example resolving to 127.0.0.1 sends Host: evil.example.
        send(res, 403, { error: 'bad_host', message: 'This request was not addressed to the local agent.', fix: `Use http://127.0.0.1:${p}.` })
        return
      }
      const origin = req.headers.origin
      if (origin !== undefined) {
        if (!origins().includes(origin)) {
          onRefusedOrigin(origin)
          send(res, 403, { error: 'origin_not_allowed', message: `The page at ${String(origin).slice(0, 100)} may not use the Rootline agent.`, fix: 'Open Rootline from its own address. A PC owner can add an origin in agent.json allowedOrigins.' })
          return
        }
        Object.assign(cors, { 'Access-Control-Allow-Origin': origin, Vary: 'Origin', 'Access-Control-Expose-Headers': 'ETag' })
      }
      if (req.method === 'OPTIONS') {
        send(res, 204, undefined, { ...cors, ...PREFLIGHT_HEADERS })
        return
      }
      if (req.method !== 'GET' && req.method !== 'HEAD') {
        const type = String(req.headers['content-type'] ?? '').split(';')[0].trim().toLowerCase()
        if (type !== 'application/json') {
          throw new AgentError(415, 'json_required', 'Requests that change something must be sent as JSON.', 'Send Content-Type: application/json.')
        }
      }
      const url = new URL(req.url ?? '/', `http://127.0.0.1:${p}`)
      const out = await route(req, { url, origin: origin ?? null })
      send(res, out.status ?? 200, out.body, { ...cors, ...(out.headers ?? {}) })
    } catch (err) {
      if (err instanceof AgentError) {
        send(res, err.status, err.body(), cors)
      } else {
        log(`[agent] ${req.method} ${req.url}: ${err?.stack ?? err}`)
        send(res, 500, { error: 'internal', message: `The agent hit an unexpected error: ${err?.message ?? err}`, fix: 'Try again. If it repeats, send the agent window text to the Rootline maintainer.' }, cors)
      }
    }
  }
}
