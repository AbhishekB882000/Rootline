#!/usr/bin/env node
// The local portal in a release (B2-001, D2): serves the built dist\ folder on http://localhost:<ports.portal>
// (5173 unless config.json says otherwise). --open: open it in the browser once it is listening.
// Static files only. Tools, records and the data folder go through the Rootline agent (D1), so
// there are no /api routes here. Node standard library only: the release has no node_modules.
import { spawn } from 'node:child_process'
import { createReadStream } from 'node:fs'
import { stat } from 'node:fs/promises'
import { createServer } from 'node:http'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { portOwner } from '../agent/agent.mjs'
import { loadConfig, portalPort } from '../agent/lib/config.mjs'
import { configDir } from '../agent/lib/util.mjs'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'dist')

const TYPES = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8', '.json': 'application/json; charset=utf-8', '.svg': 'image/svg+xml', '.png': 'image/png',
  '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.ico': 'image/x-icon', '.woff2': 'font/woff2',
  '.woff': 'font/woff', '.txt': 'text/plain; charset=utf-8', '.map': 'application/json; charset=utf-8', '.xlsx': 'application/octet-stream',
}

/** The file for a URL path inside dist\, or index.html for app routes (SPA fallback). */
export async function resolveFile(root, urlPath) {
  let rel
  try {
    rel = decodeURIComponent(urlPath.split('?')[0])
  } catch {
    return null
  }
  const target = path.resolve(root, `.${rel.startsWith('/') ? rel : `/${rel}`}`)
  if (target !== root && !target.startsWith(root + path.sep)) return null // ../ outside dist
  const st = await stat(target).catch(() => null)
  if (st?.isFile()) return target
  // A missing asset is a 404; anything else is a portal route (/issues/123) and gets the app.
  if (rel.startsWith('/assets/') || path.extname(rel)) return null
  return path.join(root, 'index.html')
}

export function createPortalServer(root = ROOT) {
  return createServer(async (req, res) => {
    const headers = { 'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer' }
    if (req.method !== 'GET' && req.method !== 'HEAD') {
      res.writeHead(405, { ...headers, Allow: 'GET, HEAD', 'Content-Type': 'text/plain; charset=utf-8' })
      res.end('This server only serves the Rootline portal. Tools and records go through the Rootline agent.')
      return
    }
    const file = await resolveFile(root, req.url ?? '/')
    if (!file) {
      res.writeHead(404, { ...headers, 'Content-Type': 'text/plain; charset=utf-8' })
      res.end('Not found')
      return
    }
    const isIndex = path.basename(file) === 'index.html'
    const hashed = file.startsWith(path.join(root, 'assets') + path.sep)
    res.writeHead(200, {
      ...headers,
      'Content-Type': TYPES[path.extname(file).toLowerCase()] ?? 'application/octet-stream',
      'Cache-Control': isIndex ? 'no-cache' : hashed ? 'public, max-age=31536000, immutable' : 'no-cache',
    })
    if (req.method === 'HEAD') {
      res.end()
      return
    }
    createReadStream(file).on('error', () => res.destroy()).pipe(res)
  })
}

function listen(server, port, host) {
  return new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen({ port, host, exclusive: true }, () => { // reviewed-bind: called with 127.0.0.1 and ::1 only
      server.off('error', reject)
      resolve()
    })
  })
}

async function main() {
  if (!(await stat(path.join(ROOT, 'index.html')).catch(() => null))) {
    console.error(`The built portal is missing (${path.join(ROOT, 'index.html')}). Run "npm run build", or use the release zip.`)
    process.exit(1)
  }
  const cfg = await loadConfig(configDir())
  const port = portalPort(cfg)
  // localhost may resolve to 127.0.0.1 or ::1: listen on both loopback addresses, nothing else.
  const v4 = createPortalServer()
  const v6 = createPortalServer()
  try {
    await listen(v4, port, '127.0.0.1')
  } catch (err) {
    if (err.code === 'EADDRINUSE') {
      // Rootline.bat started again while its portal runs: show that one, as before [AUDIT B1].
      if (process.argv.includes('--open') && (await isRootlinePortal(port))) {
        console.log(`Rootline is already running on http://localhost:${port}. Opening it in the browser.`)
        openBrowser(`http://localhost:${port}`)
        process.exit(0)
      }
      console.error(`Port ${port} is used by ${await portOwner(port)}. Close it (another Rootline window?), or set "ports.portal" in %APPDATA%\\Rootline\\config.json.`)
      process.exit(1)
    }
    throw err
  }
  await listen(v6, port, '::1').catch(() => v6.close()) // no IPv6 loopback on this PC: 127.0.0.1 is enough
  console.log(`Rootline portal on http://localhost:${port} (also http://127.0.0.1:${port}). Close this window to stop it.`)
  if (process.argv.includes('--open')) openBrowser(`http://localhost:${port}`)
}

/** True when http://127.0.0.1:<port>/ answers with the Rootline portal page. */
export async function isRootlinePortal(port) {
  try {
    const r = await fetch(`http://127.0.0.1:${port}/`, { signal: AbortSignal.timeout(1500) })
    return r.ok && (await r.text()).includes('<title>Rootline')
  } catch {
    return false
  }
}

/** The default browser, on Windows. explorer.exe gets the URL as one argument: no shell. */
function openBrowser(url) {
  if (process.platform !== 'win32') return
  spawn('explorer.exe', [url], { detached: true, stdio: 'ignore' }).on('error', () => {}).unref()
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch((err) => {
    console.error(`The Rootline portal could not start: ${err?.stack ?? err}`)
    process.exit(1)
  })
}
