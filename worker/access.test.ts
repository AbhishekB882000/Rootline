import { beforeAll, describe, expect, it } from 'vitest'
import { createVerifier } from './access'

const TEAM = 'team.cloudflareaccess.com'
const AUD = 'aud-tag-123'
const NOW = Date.UTC(2026, 11, 15, 12) // ms

const enc = (o: unknown) => Buffer.from(JSON.stringify(o)).toString('base64url')

let good: CryptoKeyPair
let other: CryptoKeyPair
let jwks: unknown

async function sign(claims: Record<string, unknown>, keys = good, kid = 'k1'): Promise<string> {
  const head = enc({ alg: 'RS256', kid, typ: 'JWT' })
  const body = enc(claims)
  const sig = await crypto.subtle.sign('RSASSA-PKCS1-v1_5', keys.privateKey, new TextEncoder().encode(`${head}.${body}`))
  return `${head}.${body}.${Buffer.from(sig).toString('base64url')}`
}

const claims = (over: Record<string, unknown> = {}) => ({ aud: [AUD], iss: `https://${TEAM}`, email: 'Eng@Example.com', exp: NOW / 1000 + 600, iat: NOW / 1000, ...over })

beforeAll(async () => {
  const gen = () => crypto.subtle.generateKey({ name: 'RSASSA-PKCS1-v1_5', modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: 'SHA-256' }, true, ['sign', 'verify'])
  good = await gen()
  other = await gen()
  jwks = { keys: [{ ...(await crypto.subtle.exportKey('jwk', good.publicKey)), kid: 'k1' }] }
})

function verifier() {
  const calls: string[] = []
  const verify = createVerifier({ teamDomain: TEAM, aud: AUD }, async (u) => {
    calls.push(u)
    return new Response(JSON.stringify(jwks))
  }, () => NOW)
  return { verify, calls }
}

describe('Cloudflare Access login check', () => {
  it('accepts a valid token and returns the email in lower case', async () => {
    const { verify, calls } = verifier()
    expect(await verify(await sign(claims()))).toBe('eng@example.com')
    expect(calls).toEqual([`https://${TEAM}/cdn-cgi/access/certs`])
    await verify(await sign(claims()))
    expect(calls).toHaveLength(1) // keys are cached
  })

  it('refuses no token, garbage, a forged signature, another audience, issuer or an expired token', async () => {
    const { verify } = verifier()
    expect(await verify(null)).toBeNull()
    expect(await verify('a.b')).toBeNull()
    expect(await verify('x.y.z')).toBeNull()
    expect(await verify(await sign(claims(), other))).toBeNull()
    expect(await verify(await sign(claims(), other, 'unknown-kid'))).toBeNull()
    expect(await verify(await sign(claims({ aud: ['someone-else'] })))).toBeNull()
    expect(await verify(await sign(claims({ iss: 'https://evil.cloudflareaccess.com' })))).toBeNull()
    expect(await verify(await sign(claims({ exp: NOW / 1000 - 1 })))).toBeNull()
    expect(await verify(await sign(claims({ email: undefined })))).toBeNull()
    const t = await sign(claims())
    const [h, , s] = t.split('.')
    expect(await verify(`${h}.${enc(claims({ email: 'boss@example.com' }))}.${s}`)).toBeNull() // claims changed after signing
    const noneAlg = `${enc({ alg: 'none', kid: 'k1' })}.${enc(claims())}.`
    expect(await verify(noneAlg)).toBeNull()
  })
})
