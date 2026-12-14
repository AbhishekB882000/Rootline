// server/serve.mjs (B2-001, D2): static files from dist\ only, SPA fallback, nothing outside dist\.
import assert from 'node:assert/strict'
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { test } from 'node:test'
import { resolveFile } from '../../server/serve.mjs'

test('serve: files in dist, app routes get index.html, missing assets and ../ get nothing', async () => {
  const base = await mkdtemp(path.join(os.tmpdir(), 'rl-serve-'))
  try {
    const dist = path.join(base, 'dist')
    await mkdir(path.join(dist, 'assets'), { recursive: true })
    await writeFile(path.join(dist, 'index.html'), '<!doctype html>')
    await writeFile(path.join(dist, 'assets', 'app-abc123.js'), '')
    await writeFile(path.join(base, 'secret.txt'), 'no')
    assert.equal(await resolveFile(dist, '/'), path.join(dist, 'index.html'))
    assert.equal(await resolveFile(dist, '/issues/ISS-12?x=1'), path.join(dist, 'index.html'))
    assert.equal(await resolveFile(dist, '/assets/app-abc123.js'), path.join(dist, 'assets', 'app-abc123.js'))
    assert.equal(await resolveFile(dist, '/assets/missing.js'), null)
    assert.equal(await resolveFile(dist, '/favicon.ico'), null)
    for (const evil of ['/../secret.txt', '/%2e%2e/secret.txt', '/..%5csecret.txt', '/%E0%A4%A']) {
      assert.equal(await resolveFile(dist, evil), null, evil)
    }
  } finally {
    await rm(base, { recursive: true, force: true })
  }
})
