// configProblem is a hand-written mirror of shared/config.schema.json (the agent has no
// dependencies, so no ajv). These tests keep the two in step [B6-001].
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { writeFile } from 'node:fs/promises'
import path from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { DEFAULT_PORTS, configProblem, defaultConfig, unknownConfigKeys } from '../lib/config.mjs'
import { startAgent } from './helpers.mjs'

const here = path.dirname(fileURLToPath(import.meta.url))
const schema = JSON.parse(readFileSync(path.join(here, '..', '..', 'shared', 'config.schema.json'), 'utf8'))
const props = schema.properties
const base = { schemaVersion: 1 }

test('the defaults pass and every schema key is known', () => {
  assert.equal(configProblem(defaultConfig()), null)
  assert.deepEqual(unknownConfigKeys(Object.fromEntries(Object.keys(props).map((k) => [k, null]))), [])
})

test('every port in the schema is checked, and no other', () => {
  assert.deepEqual(Object.keys(DEFAULT_PORTS).sort(), Object.keys(props.ports.properties).sort())
  for (const name of Object.keys(props.ports.properties)) {
    assert.match(configProblem({ ...base, ports: { [name]: 'abc' } }), new RegExp(`^ports\\.${name}: `))
    assert.match(configProblem({ ...base, ports: { [name]: 70000 } }), new RegExp(`^ports\\.${name}: `))
    assert.equal(configProblem({ ...base, ports: { [name]: 8080 } }), null)
  }
  assert.match(configProblem({ ...base, ports: { nope: 1 } }), /^ports\.nope: /)
})

test('network settings follow the schema', () => {
  const net = props.network.properties
  for (const value of net.csmsBind.enum) assert.equal(configProblem({ ...base, network: { csmsBind: value } }), null)
  assert.match(configProblem({ ...base, network: { csmsBind: 'everywhere' } }), /^network\.csmsBind: /)
  assert.match(configProblem({ ...base, network: { csmsAdapterIp: 5 } }), /^network\.csmsAdapterIp: /)
  assert.match(configProblem({ ...base, network: { allowAllInterfaces: 'yes' } }), /^network\.allowAllInterfaces: /)
  assert.match(configProblem({ ...base, network: { other: 1 } }), /^network\.other: /)
  assert.deepEqual(Object.keys(net).sort(), ['allowAllInterfaces', 'csmsAdapterIp', 'csmsBind'])
})

test('the other top-level checks match the schema', () => {
  assert.match(configProblem({ schemaVersion: 2 }), /^schemaVersion: /)
  assert.match(configProblem({ ...base, dataRoot: '' }), /^dataRoot: /)
  assert.match(configProblem({ ...base, certsDir: 3 }), /^certsDir: /)
  assert.match(configProblem({ ...base, minFreeSpaceMB: -1 }), /^minFreeSpaceMB: /)
  assert.match(configProblem({ ...base, tools: { EVAC: 1 } }), /^tools\.EVAC: /)
})

test('health lists config.json problems for the portal', async () => {
  const a = await startAgent()
  try {
    assert.deepEqual((await a.req('GET', '/v1/health')).json.configErrors, [])
    await writeFile(path.join(a.configDir, 'config.json'), JSON.stringify({ schemaVersion: 1, ports: { dlb: 'abc' } }))
    const h = await a.req('GET', '/v1/health')
    assert.equal(h.status, 200)
    assert.equal(h.json.configErrors.length, 1)
    assert.match(h.json.configErrors[0].message, /ports\.dlb/)
    assert.ok(h.json.configErrors[0].fix)
  } finally {
    await a.done()
  }
})
