// Pairing, tokens and roles (04 §3, P3 §3.4).
// A browser pairs once with a 6-digit code shown in the agent's console; it then sends the token
// as X-Rootline-Token. Only the token's SHA-256 is stored, in agent.json.
import { createHash, randomBytes, randomInt, timingSafeEqual } from 'node:crypto'
import path from 'node:path'
import { AgentError, isoNow, readJson, writeAtomic } from './util.mjs'

export const CODE_TTL_MS = 2 * 60 * 1000
export const MAX_WRONG = 5
export const LOCKOUT_MS = 10 * 60 * 1000
export const RATE_PER_MIN = 5
const ROLE_RANK = { viewer: 0, tester: 1, admin: 2 }

export const sha256 = (s) => createHash('sha256').update(s).digest('hex')

/**
 * @param {{
 *   agentJson: () => object, saveAgentJson: (a: object) => Promise<void>, configDir: string,
 *   windowsUser: string, audit: Function, showCode: (code: string, expiresAt: Date) => void,
 *   now?: () => number }} opts
 */
/**
 * CI smoke test only (P7 7.2): a fixed pairing code from ROOTLINE_AGENT_TEST_CODE, honoured only
 * when NODE_ENV=test. A release never sets NODE_ENV, so codes stay random there.
 */
export function testCode(env = process.env) {
  return env.NODE_ENV === 'test' && /^\d{6}$/.test(env.ROOTLINE_AGENT_TEST_CODE ?? '') ? env.ROOTLINE_AGENT_TEST_CODE : null
}

export function createAuth({ agentJson, saveAgentJson, configDir, windowsUser, audit, showCode, now = Date.now }) {
  let pending = null // { code, expires }
  let wrong = 0
  let lockedUntil = 0
  const calls = { start: [], finish: [] }

  function rateLimit(kind) {
    const t = now()
    calls[kind] = calls[kind].filter((x) => t - x < 60_000)
    if (calls[kind].length >= RATE_PER_MIN) {
      throw new AgentError(429, 'rate_limited', 'Too many pairing requests in the last minute.', 'Wait a minute, then try again.')
    }
    calls[kind].push(t)
  }

  function checkLock() {
    const left = lockedUntil - now()
    if (left > 0) {
      const min = Math.ceil(left / 60_000)
      throw new AgentError(429, 'pair_locked', `Pairing is locked after ${MAX_WRONG} wrong codes.`, `Wait ${min} minute${min > 1 ? 's' : ''}, then start pairing again.`, { retryAfterS: Math.ceil(left / 1000) })
    }
  }

  async function pairStart() {
    rateLimit('start')
    checkLock()
    const code = testCode() ?? String(randomInt(0, 1_000_000)).padStart(6, '0')
    pending = { code, expires: now() + CODE_TTL_MS }
    showCode(code, new Date(pending.expires))
    return { expiresInS: CODE_TTL_MS / 1000 }
  }

  async function pairFinish(code, origin) {
    rateLimit('finish')
    checkLock()
    if (!pending || now() > pending.expires) {
      pending = null
      throw new AgentError(400, 'pair_expired', 'No pairing code is waiting, or it expired (codes last 2 minutes).', 'Click "Connect this PC" again and type the new code.')
    }
    const ok = typeof code === 'string' && code.length === 6 && timingSafeEqual(Buffer.from(code), Buffer.from(pending.code))
    if (!ok) {
      wrong += 1
      await audit('pair_fail', { origin, detail: `wrong code ${wrong}/${MAX_WRONG}` })
      if (wrong >= MAX_WRONG) {
        pending = null
        wrong = 0
        lockedUntil = now() + LOCKOUT_MS
        throw new AgentError(429, 'pair_locked', `${MAX_WRONG} wrong codes: pairing is locked for 10 minutes.`, 'Wait 10 minutes, then start pairing again.', { retryAfterS: LOCKOUT_MS / 1000 })
      }
      throw new AgentError(401, 'pair_wrong_code', 'That code is not the one shown in the Rootline Agent window.', `Check the code in the agent window. ${MAX_WRONG - wrong} tries left.`)
    }
    pending = null // single use
    wrong = 0
    const token = randomBytes(32).toString('base64url')
    const a = agentJson()
    a.tokens.push({ id: randomBytes(6).toString('hex'), hash: sha256(token), origin, created: isoNow(new Date(now())) })
    await saveAgentJson(a)
    const firstAdmin = await ensureRolesFile()
    await audit('pair', { origin, result: 'ok', detail: firstAdmin ? `${windowsUser} made admin (no roles.json yet)` : undefined })
    return { token, user: windowsUser, role: await role() }
  }

  /** The stored entry for this token, or null. */
  function verify(token) {
    if (typeof token !== 'string' || token.length < 20) return null
    const h = Buffer.from(sha256(token))
    return agentJson().tokens.find((t) => typeof t.hash === 'string' && t.hash.length === h.length && timingSafeEqual(Buffer.from(t.hash), h)) ?? null
  }

  async function forget(token, origin) {
    const entry = verify(token)
    if (!entry) return false
    const a = agentJson()
    a.tokens = a.tokens.filter((t) => t.id !== entry.id)
    await saveAgentJson(a)
    await audit('unpair', { origin, result: 'ok' })
    return true
  }

  const rolesFile = path.join(configDir, 'roles.json')

  /** First pairing on a PC with no roles.json: the Windows user running the agent becomes admin. */
  async function ensureRolesFile() {
    const existing = await readJson(rolesFile).catch(() => null)
    if (existing !== undefined) return false
    await writeAtomic(rolesFile, JSON.stringify({ admins: [windowsUser], viewers: [] }, null, 2))
    return true
  }

  /** The role of the Windows account running the agent (P3 §3.4). Not listed = tester. */
  async function role() {
    let r
    try {
      r = await readJson(rolesFile)
    } catch {
      return 'viewer' // a broken roles.json must not grant more than it says: least privilege
    }
    if (!r) return 'tester'
    const has = (list) => Array.isArray(list) && list.some((u) => typeof u === 'string' && u.toLowerCase() === windowsUser.toLowerCase())
    if (has(r.admins)) return 'admin'
    if (has(r.viewers)) return 'viewer'
    return 'tester'
  }

  async function requireRole(needed, origin) {
    const have = await role()
    if (ROLE_RANK[have] < ROLE_RANK[needed]) {
      await audit('role_denied', { origin, result: 'denied', detail: `needs ${needed}, has ${have}` })
      throw new AgentError(403, 'role_required', `This needs the ${needed} role; ${windowsUser} is ${have === 'admin' ? 'an' : 'a'} ${have}.`, 'Ask a Rootline admin on this PC (listed in roles.json)')
    }
    return have
  }

  return { pairStart, pairFinish, verify, forget, role, requireRole }
}
