/**
 * Who is calling: the Cloudflare Access login in front of the hosted portal. Access puts a signed
 * JWT in the Cf-Access-Jwt-Assertion header of every request it lets through; the Worker checks
 * the signature (the team's public keys), the audience (this Access application) and the expiry.
 * Without a valid one there is no user, and the records API answers 401.
 */

export interface AccessConfig {
  /** e.g. myteam.cloudflareaccess.com */
  teamDomain: string
  /** The Access application's AUD tag. */
  aud: string
}

interface Jwk extends JsonWebKey {
  kid?: string
}

type Fetch = (url: string) => Promise<Response>

const b64url = (s: string): Uint8Array<ArrayBuffer> => {
  const b = atob(s.replace(/-/g, '+').replace(/_/g, '/').padEnd(Math.ceil(s.length / 4) * 4, '='))
  const out = new Uint8Array(b.length)
  for (let i = 0; i < b.length; i++) out[i] = b.charCodeAt(i)
  return out
}

const json = (part: string): Record<string, unknown> => JSON.parse(new TextDecoder().decode(b64url(part))) as Record<string, unknown>

/** Keeps the team's keys for 10 minutes; a token signed by a key not yet seen fetches them again. */
export function createVerifier(cfg: AccessConfig, fetcher: Fetch = (u) => fetch(u), now: () => number = () => Date.now()) {
  const domain = cfg.teamDomain.replace(/^https?:\/\//, '').replace(/\/+$/, '')
  const issuer = `https://${domain}`
  let cache: { at: number; keys: Map<string, CryptoKey> } | null = null

  async function keys(force: boolean): Promise<Map<string, CryptoKey>> {
    if (cache && !force && now() - cache.at < 10 * 60_000) return cache.keys
    const res = await fetcher(`${issuer}/cdn-cgi/access/certs`)
    if (!res.ok) throw new Error(`Access certs: HTTP ${res.status}`)
    const body = (await res.json()) as { keys?: Jwk[] }
    const map = new Map<string, CryptoKey>()
    for (const k of body.keys ?? []) {
      if (!k.kid || k.kty !== 'RSA') continue
      map.set(k.kid, await crypto.subtle.importKey('jwk', k, { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' }, false, ['verify']))
    }
    cache = { at: now(), keys: map }
    return map
  }

  /** The signed-in email, or null for a missing, forged, expired or foreign token. */
  return async function verify(token: string | null): Promise<string | null> {
    if (!token) return null
    const parts = token.split('.')
    if (parts.length !== 3) return null
    let header: Record<string, unknown>
    let claims: Record<string, unknown>
    try {
      header = json(parts[0])
      claims = json(parts[1])
    } catch {
      return null
    }
    if (header.alg !== 'RS256' || typeof header.kid !== 'string') return null
    let key = (await keys(false)).get(header.kid)
    if (!key) key = (await keys(true)).get(header.kid)
    if (!key) return null
    const ok = await crypto.subtle.verify('RSASSA-PKCS1-v1_5', key, b64url(parts[2]), new TextEncoder().encode(`${parts[0]}.${parts[1]}`))
    if (!ok) return null
    const aud = Array.isArray(claims.aud) ? claims.aud : [claims.aud]
    if (!aud.includes(cfg.aud)) return null
    if (claims.iss !== issuer) return null
    const t = now() / 1000
    if (typeof claims.exp !== 'number' || claims.exp < t) return null
    if (typeof claims.nbf === 'number' && claims.nbf > t + 60) return null
    return typeof claims.email === 'string' && claims.email ? claims.email.toLowerCase() : null
  }
}
