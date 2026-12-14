// The data root: read, check, pick and recreate (A4-001). Same checks as
// rootline_common.paths.check_data_root, so the portal and the tools agree on "usable".
import { spawn } from 'node:child_process'
import { mkdir, open, stat, statfs, unlink } from 'node:fs/promises'
import path from 'node:path'
import { randomBytes } from 'node:crypto'
import { AgentError, isInside } from './util.mjs'
import { DEFAULT_MIN_FREE_MB } from './config.mjs'

export class DataRootUnavailable extends Error {
  constructor(root, reason, fix) {
    super(`The data folder ${root} can't be used: ${reason}.`)
    this.root = root
    this.reason = reason
    this.fix = fix || 'Plug in the drive or choose another data folder in the portal under Settings.'
  }
}

/**
 * Validate a (candidate) data root. Returns {path, created}. Throws DataRootUnavailable.
 * @param {string} root
 * @param {{ installDir: string, minFreeMB?: number, create?: boolean }} opts
 */
export async function checkDataRoot(root, { installDir, minFreeMB = DEFAULT_MIN_FREE_MB, create = true }) {
  if (typeof root !== 'string' || !path.isAbsolute(root)) throw new DataRootUnavailable(root, 'it is not a full path (e.g. E:\\RootlineData)')
  root = path.resolve(root)
  if (isInside(root, installDir)) {
    throw new DataRootUnavailable(root, `it is inside the Rootline program folder (${installDir})`,
      'Choose a folder outside the Rootline folder, so updating or deleting the program never deletes test data.')
  }
  if (process.platform === 'win32') {
    const drive = path.parse(root).root
    if (/^[A-Za-z]:\\$/.test(drive) && !(await stat(drive).then(() => true, () => false))) {
      throw new DataRootUnavailable(root, `drive ${drive.slice(0, 2)} not available`)
    }
  }
  let created = false
  const st = await stat(root).catch(() => null)
  if (!st) {
    if (!create) throw new DataRootUnavailable(root, 'the folder does not exist', 'Click Recheck to create it again, or choose another data folder.')
    try {
      await mkdir(root, { recursive: true })
    } catch (err) {
      throw new DataRootUnavailable(root, `it could not be created (${err.code || err.message})`)
    }
    created = true
  } else if (!st.isDirectory()) {
    throw new DataRootUnavailable(root, 'a file with that name is in the way')
  }
  const probe = path.join(root, `.rootline_probe-${process.pid}-${randomBytes(4).toString('hex')}`)
  try {
    const fh = await open(probe, 'wx')
    await fh.writeFile('ok')
    await fh.close()
    await unlink(probe)
  } catch (err) {
    throw new DataRootUnavailable(root, `it is not writable (${err.code || err.message})`)
  }
  const fs = await statfs(root)
  const freeMB = Math.floor((fs.bavail * fs.bsize) / (1024 * 1024))
  if (freeMB < minFreeMB) {
    throw new DataRootUnavailable(root, `only ${freeMB} MB free, ${minFreeMB} MB needed`, 'Free some space on that drive or choose another folder.')
  }
  return { path: root, created }
}

export function notSetError() {
  return new AgentError(412, 'data_root_not_set', 'No data folder is set on this PC yet.',
    'Choose the data folder in the portal under Settings (an admin on this PC can do it).')
}

export function unavailableError(err) {
  return new AgentError(409, 'data_root_unavailable', err.message, err.fix, { path: err.root, reason: err.reason })
}

const PICK_SCRIPT = (title) => `
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$owner = New-Object System.Windows.Forms.Form
$owner.TopMost = $true
$owner.ShowInTaskbar = $false
$owner.Opacity = 0
$owner.StartPosition = 'CenterScreen'
$owner.Show()
$owner.Activate()
$d = New-Object System.Windows.Forms.FolderBrowserDialog
$d.Description = '${title.replace(/'/g, "''")}'
$d.ShowNewFolderButton = $true
$r = $d.ShowDialog($owner)
$owner.Close()
if ($r -eq [System.Windows.Forms.DialogResult]::OK) { [Console]::Out.Write($d.SelectedPath) }
`

/**
 * The Windows folder dialog on this PC, in front of other windows. Resolves the chosen folder or null
 * (cancelled). Gives up after `timeoutMs` (the dialog is closed).
 */
export function pickFolderWindows(title = 'Choose the Rootline data folder', { timeoutMs = 5 * 60 * 1000 } = {}) {
  if (process.platform !== 'win32') return Promise.reject(new AgentError(501, 'not_windows', 'The folder dialog only exists on Windows.', 'Set dataRoot in config.json by hand.'))
  const encoded = Buffer.from(PICK_SCRIPT(title), 'utf16le').toString('base64')
  return new Promise((resolve, reject) => {
    const ps = spawn('powershell.exe', ['-NoProfile', '-NonInteractive', '-STA', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', encoded], { windowsHide: true })
    let out = ''
    let errText = ''
    ps.stdout.on('data', (d) => (out += d.toString('utf8')))
    ps.stderr.on('data', (d) => (errText += d.toString('utf8')))
    const timer = setTimeout(() => ps.kill(), timeoutMs)
    ps.on('error', (err) => {
      clearTimeout(timer)
      reject(new AgentError(500, 'picker_failed', `The folder dialog could not start: ${err.message}`, 'Check that Windows PowerShell is available on this PC.'))
    })
    ps.on('close', (codeNum) => {
      clearTimeout(timer)
      if (codeNum !== 0) {
        reject(new AgentError(500, 'picker_failed', `The folder dialog failed: ${errText.trim().split('\n')[0] || `exit ${codeNum}`}`, 'Try again; if it keeps failing, set dataRoot in config.json by hand.'))
        return
      }
      resolve(out.trim() || null)
    })
  })
}
