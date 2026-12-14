// The newest sessions from {dataRoot}\sessions_index.json (written by rootline_common.session).
// Read only: a damaged index is reported, never moved or rewritten here.
import path from 'node:path'
import { AgentError, readJson } from './util.mjs'

export async function latestSessions(root, limit = 2) {
  const n = Math.min(Math.max(Number.parseInt(limit, 10) || 2, 1), 100)
  let data
  try {
    data = await readJson(path.join(root, 'sessions_index.json'))
  } catch {
    throw new AgentError(409, 'index_corrupt', 'sessions_index.json in the data folder is damaged.',
      'Start any tool session: the tool keeps the damaged file as .corrupt-<time> and starts a new index.')
  }
  const sessions = Array.isArray(data?.sessions) ? data.sessions.filter((s) => s && typeof s === 'object') : []
  const t = (s) => {
    const v = Date.parse(s.start)
    return Number.isNaN(v) ? -Infinity : v
  }
  return sessions.sort((a, b) => t(b) - t(a)).slice(0, n)
}
