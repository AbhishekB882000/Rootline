// [AUDIT B1] The local portal is allowed on config.json ports.portal (5173 when not set): http://localhost
// and http://127.0.0.1 on that one port, nothing else. Rootline.bat and serve.mjs open that port.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { allowedOrigins, localOrigins, portalPort } from '../lib/config.mjs'
import { HOSTED, startAgent } from './helpers.mjs'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..')

test('localOrigins / allowedOrigins follow the portal port', () => {
  assert.deepEqual(localOrigins(), ['http://localhost:5173', 'http://127.0.0.1:5173'])
  assert.deepEqual(localOrigins(5180), ['http://localhost:5180', 'http://127.0.0.1:5180'])
  assert.throws(() => localOrigins(0))
  const a = { hostedOrigin: HOSTED }
  assert.deepEqual(allowedOrigins(a, 5180), [HOSTED, 'http://localhost:5180', 'http://127.0.0.1:5180'])
  assert.deepEqual(allowedOrigins({ ...a, allowedOrigins: ['http://localhost:6000'] }, 5180), ['http://localhost:6000'])
  assert.equal(portalPort({ ports: {} }), 5173)
  assert.equal(portalPort({ ports: { portal: 5180 } }), 5180)
})

test('ports.portal = 5180: that port is allowed on localhost and 127.0.0.1, 5173 and other hosts are not', async () => {
  const a = await startAgent({ portalPort: 5180 })
  try {
    for (const origin of ['http://localhost:5180', 'http://127.0.0.1:5180', HOSTED]) {
      assert.equal((await a.req('GET', '/v1/health', { origin })).status, 200, origin)
    }
    for (const origin of ['http://localhost:5173', 'http://127.0.0.1:5173', 'http://localhost:5181', 'https://localhost:5180', 'http://192.168.1.10:5180', 'http://[::1]:5180']) {
      const r = await a.req('GET', '/v1/health', { origin })
      assert.equal(r.status, 403, origin)
      assert.equal(r.json.error, 'origin_not_allowed', origin)
    }
  } finally {
    await a.done()
  }
})

test('no ports.portal: the local portal is allowed on 5173 only', async () => {
  const a = await startAgent()
  try {
    assert.equal((await a.req('GET', '/v1/health', { origin: 'http://localhost:5173' })).status, 200)
    assert.equal((await a.req('GET', '/v1/health', { origin: 'http://localhost:5180' })).status, 403)
  } finally {
    await a.done()
  }
})

test('Rootline.bat and serve.mjs open the portal on its configured port, not a fixed 5173', async () => {
  const bat = await readFile(path.join(ROOT, 'Rootline.bat'), 'utf8')
  assert.doesNotMatch(bat, /start\s+""\s+"http:\/\/localhost:\d+"/i, 'Rootline.bat must not open a fixed port')
  assert.match(bat, /"%NODE%" "%~dp0server\\serve\.mjs" --open/)
  const serve = await readFile(path.join(ROOT, 'server', 'serve.mjs'), 'utf8')
  assert.match(serve, /const port = portalPort\(cfg\)/)
  assert.match(serve, /openBrowser\(`http:\/\/localhost:\$\{port\}`\)/)
})
