// Tools: the Test_Automation\tools.json manifest, launch, status and stop (04 §4, B4-003, B2-002).
// The browser only ever sends a tool id; the launcher path comes from the manifest on this PC.
import { spawn as nodeSpawn, execFile } from 'node:child_process'
import { stat, unlink } from 'node:fs/promises'
import path from 'node:path'
import { AgentError, isInside, pidAlive as realPidAlive, readJson } from './util.mjs'

const LAUNCHABLE = new Set(['.bat', '.cmd', '.exe'])
const ID_RE = /^[a-z0-9][a-z0-9-]{0,40}$/

/** .bat/.cmd go through cmd (Node refuses to spawn them directly since CVE-2024-27980). */
export function spawnLauncher(target) {
  const isScript = path.extname(target).toLowerCase() !== '.exe'
  // cmd /d /s /c ""path"" keeps the path whole when a folder name has spaces, ( ) or & in it.
  const child = isScript
    ? nodeSpawn('cmd.exe', ['/d', '/s', '/c', `""${target}""`], { cwd: path.dirname(target), detached: true, stdio: 'ignore', windowsHide: false, windowsVerbatimArguments: true })
    : nodeSpawn(target, [], { cwd: path.dirname(target), detached: true, stdio: 'ignore', windowsHide: false })
  return new Promise((resolve, reject) => {
    child.once('error', reject)
    child.once('spawn', () => {
      child.unref()
      resolve(child.pid)
    })
  })
}

/** taskkill without /F asks windows to close (a Qt tool runs its shutdown); with /F it kills. */
export function taskkill(pid, { force }) {
  return new Promise((resolve) => {
    execFile('taskkill.exe', ['/PID', String(pid), '/T', ...(force ? ['/F'] : [])], { windowsHide: true }, (err) => resolve(!err))
  })
}

/** POST {} to a tool's /api/shutdown (rootline_common.web.local_only expects JSON). */
export async function postShutdown(url, timeoutMs = 2000) {
  try {
    const res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}', signal: AbortSignal.timeout(timeoutMs) })
    return res.ok
  } catch {
    return false
  }
}

/**
 * @param {{
 *   testAutomationDir: () => string, runDirs: () => Promise<string[]>, ports: () => Promise<Record<string, number>>,
 *   audit: Function, platform?: string, spawn?: (target: string) => Promise<number>,
 *   kill?: (pid: number, o: {force: boolean}) => Promise<boolean>, shutdown?: (url: string) => Promise<boolean>,
 *   pidAlive?: (pid: number) => boolean, sleep?: (ms: number) => Promise<void>, graceMs?: number }} opts
 */
export function createTools({
  testAutomationDir, runDirs, ports, audit, platform = process.platform, spawn = spawnLauncher, kill = taskkill,
  shutdown = postShutdown, pidAlive = realPidAlive, sleep = (ms) => new Promise((r) => setTimeout(r, ms)), graceMs = 10_000,
}) {
  /** pid of the launcher (cmd.exe) the agent started, by tool id. */
  const tracked = new Map()

  async function manifest() {
    const dir = testAutomationDir()
    let m
    try {
      m = await readJson(path.join(dir, 'tools.json'))
    } catch (err) {
      throw new AgentError(500, 'manifest_invalid', `tools.json in ${dir} can't be read (${err.message}).`, 'Restore tools.json from the Rootline package.')
    }
    if (!m || !Array.isArray(m.tools)) throw new AgentError(500, 'manifest_missing', `tools.json was not found in ${dir}.`, 'Check testAutomationDir in %APPDATA%\\Rootline\\agent.json.')
    return m.tools.filter((t) => typeof t?.id === 'string' && ID_RE.test(t.id))
  }

  async function find(id) {
    if (typeof id !== 'string' || !ID_RE.test(id)) throw unknown(id)
    const tool = (await manifest()).find((t) => t.id === id)
    if (!tool) throw unknown(id)
    return tool
  }

  const unknown = (id) => new AgentError(404, 'unknown_tool', `There is no tool "${String(id).slice(0, 60)}" in tools.json on this PC.`, 'Update the Rootline package on this PC, or check the tool id.')

  /** The launcher's full path, refused if it is not a .bat/.cmd/.exe inside Test_Automation. */
  function launcherPath(tool) {
    const dir = testAutomationDir()
    const target = path.resolve(dir, tool.folder ?? '', tool.launcher ?? '')
    if (!LAUNCHABLE.has(path.extname(target).toLowerCase()) || !isInside(target, dir) || target === path.resolve(dir)) {
      throw new AgentError(500, 'manifest_invalid', `tools.json entry "${tool.id}" points at ${target}, which is not a launcher inside Test_Automation.`, 'Restore tools.json from the Rootline package.')
    }
    return target
  }

  async function installed(tool) {
    return stat(launcherPath(tool)).then((s) => s.isFile(), () => false)
  }

  /** The tool's run file ({dataRoot}\run\<CODE>.json or %APPDATA%\Rootline\run\<CODE>.json), whose pid is alive. */
  async function runInfo(tool) {
    const found = []
    for (const dir of await runDirs()) {
      const file = path.join(dir, `${tool.code}.json`)
      const info = await readJson(file).catch(() => undefined)
      if (info && Number.isInteger(info.pid)) found.push({ ...info, file, alive: pidAlive(info.pid) })
    }
    return { live: found.find((f) => f.alive) ?? null, stale: found.filter((f) => !f.alive) }
  }

  async function status(tool) {
    const t = tracked.get(tool.id)
    const trackedAlive = t !== undefined && pidAlive(t)
    if (t !== undefined && !trackedAlive) tracked.delete(tool.id)
    const { live } = await runInfo(tool)
    const running = trackedAlive || live !== null
    let url = live?.url ?? null
    if (running && !url && tool.kind === 'web' && tool.webPort) {
      const p = (await ports())[tool.webPort]
      if (p) url = `http://127.0.0.1:${p}`
    }
    return { running, pid: live?.pid ?? (trackedAlive ? t : null), url }
  }

  /** Where a web tool's page opens, from config.json ports (B9-002): shown even when it isn't running. */
  async function webUrl(tool) {
    if (tool.kind !== 'web' || !tool.webPort) return null
    const p = (await ports())[tool.webPort]
    return p ? `http://127.0.0.1:${p}` : null
  }

  async function list() {
    const tools = await manifest()
    return Promise.all(tools.map(async (t) => ({
      id: t.id, portalId: t.portalId ?? null, code: t.code, name: t.name, kind: t.kind,
      installed: await installed(t).catch(() => false), webUrl: await webUrl(t), ...(await status(t)),
    })))
  }

  async function launch(id, origin) {
    const tool = await find(id)
    const target = launcherPath(tool)
    if (!(await installed(tool))) {
      throw new AgentError(404, 'not_installed', `${tool.name} is not installed on this PC (${target} is missing).`, 'Copy the full Rootline package to this PC, or update it.')
    }
    const st = await status(tool)
    if (st.running) {
      throw new AgentError(409, 'already_running', `${tool.name} is already running${st.pid ? ` (pid ${st.pid})` : ''}.`, st.url ? 'Click Open to go to it.' : 'Switch to its window.', { url: st.url, pid: st.pid })
    }
    if (platform !== 'win32') throw new AgentError(501, 'not_windows', 'The test tools only run on Windows.', 'Open the portal on the Windows test PC.')
    let pid
    try {
      pid = await spawn(target)
    } catch (err) {
      await audit('launch', { origin, toolId: tool.id, result: 'error', detail: err.message })
      throw new AgentError(500, 'launch_failed', `${tool.name} could not be started: ${err.message}`, 'Start it from its folder once to see the error.')
    }
    tracked.set(tool.id, pid)
    await audit('launch', { origin, toolId: tool.id, pid, result: 'ok' })
    return { pid }
  }

  /** Every pid of this tool that is still alive: its own (run file) and the launcher's. */
  async function pids(tool) {
    const { live, stale } = await runInfo(tool)
    const list = []
    if (live) list.push(live.pid)
    const t = tracked.get(tool.id)
    if (t !== undefined && pidAlive(t)) list.push(t)
    return { list, live, stale }
  }

  async function waitGone(list, ms) {
    const until = Date.now() + ms
    while (list.some(pidAlive)) {
      if (Date.now() >= until) return false
      await sleep(200)
    }
    return true
  }

  /**
   * 1) the tool's shutdownUrl (web tools), 2) a close request to its windows (GUI tools run their
   * shutdown), each followed by up to 10 s of waiting, 3) taskkill /T /F. Then the run file is removed.
   */
  async function stop(id, origin) {
    const tool = await find(id)
    const { list, live, stale } = await pids(tool)
    let method = 'not_running'
    if (list.length) {
      method = null
      if (live?.shutdownUrl && (await shutdown(live.shutdownUrl)) && (await waitGone([live.pid], graceMs))) method = 'shutdown_url'
      if (!method && live && (await kill(live.pid, { force: false })) && (await waitGone([live.pid], graceMs))) method = 'close'
      const left = list.filter(pidAlive)
      for (const pid of left) await kill(pid, { force: true }) // the tool, then its launcher console (a "pause" keeps it open)
      if (!method) method = 'kill'
      if (!(await waitGone(list, 3000))) {
        await audit('stop', { origin, toolId: tool.id, pid: list[0], result: 'error', detail: 'still running after taskkill /F' })
        throw new AgentError(500, 'stop_failed', `${tool.name} is still running after a forced stop.`, 'Close it from Task Manager.')
      }
    }
    tracked.delete(tool.id)
    for (const f of [...stale, ...(live ? [live] : [])]) await unlink(f.file).catch(() => {})
    await audit('stop', { origin, toolId: tool.id, pid: list[0], result: 'ok', detail: method })
    return { stopped: true, method }
  }

  return { manifest, list, launch, stop }
}
