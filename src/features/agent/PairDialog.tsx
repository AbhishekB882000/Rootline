import { useCallback, useEffect, useState } from 'react'
import { Loader2, Play } from 'lucide-react'
import { AGENT_DOWNLOAD_URL } from '@/config'
import { agentClient } from '@/services/agentClient'
import { NOT_STARTED_MESSAGE, startLocalAgent } from '@/services/startAgent'
import { initStore } from '@/services/storeSync'
import { Modal } from '@/components/ui/Modal'
import { Button } from '@/components/ui/Button'
import { Field, TextInput } from '@/components/ui/form'

/** "Connect this PC": the agent shows a 6-digit code in its window; the user types it here. */
export function PairDialog({ onClose }: { onClose: () => void }) {
  const [code, setCode] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [started, setStarted] = useState(false)
  const [notRunning, setNotRunning] = useState(false)
  const [starting, setStarting] = useState(false)

  const begin = useCallback((isCancelled: () => boolean) => {
    return agentClient
      .pairStart()
      .then(() => {
        if (isCancelled()) return
        setError('')
        setStarted(true)
        setNotRunning(false)
      })
      .catch((err: Error & { fix?: string; code?: string }) => {
        if (isCancelled()) return
        setError(`${err.message} ${err.fix ?? ''}`.trim())
        setNotRunning(err.code === 'not_running')
      })
  }, [])

  useEffect(() => {
    let cancelled = false
    void begin(() => cancelled)
    return () => {
      cancelled = true
    }
  }, [begin])

  // The agent isn't running: start it through the installer's link, then ask it for a code.
  const startAgent = async () => {
    setStarting(true)
    setError('')
    try {
      if (await startLocalAgent()) await begin(() => false)
      else setError(NOT_STARTED_MESSAGE)
    } finally {
      setStarting(false)
    }
  }

  const finish = async () => {
    setBusy(true)
    setError('')
    try {
      await agentClient.pairFinish(code)
      await initStore()
      onClose()
    } catch (err) {
      const e = err as Error & { fix?: string }
      setError(`${e.message} ${e.fix ?? ''}`.trim())
    } finally {
      setBusy(false)
    }
  }

  const digits = code.replace(/\D/g, '')
  return (
    <Modal
      title="Connect this PC"
      description="Type the 6-digit code shown in the Rootline Agent window on this PC. The code is valid for 2 minutes."
      onClose={onClose}
      footer={
        <>
          <Button size="sm" onClick={onClose}>
            Cancel
          </Button>
          <Button size="sm" variant="primary" disabled={digits.length !== 6 || busy || !started} onClick={finish}>
            {busy && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
            Connect
          </Button>
        </>
      }
    >
      <Field label="Code from the agent window">
        {(id) => (
          <TextInput
            id={id}
            autoFocus
            inputMode="numeric"
            autoComplete="one-time-code"
            maxLength={7}
            value={code}
            onChange={(e) => setCode(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && digits.length === 6 && void finish()}
            className="font-mono tracking-widest"
          />
        )}
      </Field>
      {error && (
        <p role="alert" className="mt-2 text-2xs text-danger-ink">
          {error}
        </p>
      )}
      {notRunning && (
        <Button size="sm" variant="primary" className="mt-2" onClick={startAgent} disabled={starting}>
          {starting ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <Play className="size-3.5" aria-hidden />}
          {starting ? 'Starting…' : 'Start agent'}
        </Button>
      )}
      {notRunning && (
        <p className="mt-2 text-2xs text-fg-muted">
          No Rootline Agent on this PC yet?{' '}
          {AGENT_DOWNLOAD_URL ? (
            <a href={AGENT_DOWNLOAD_URL} target="_blank" rel="noopener noreferrer" className="font-medium text-accent-strong hover:underline">
              Download the installer
            </a>
          ) : (
            'Ask your Rootline admin for the installer'
          )}
          , run it, then open this dialog again. You only need the agent to launch tools; records work without it.
        </p>
      )}
    </Modal>
  )
}
