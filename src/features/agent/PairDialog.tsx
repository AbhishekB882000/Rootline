import { useEffect, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { AGENT_DOWNLOAD_URL } from '@/config'
import { agentClient } from '@/services/agentClient'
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

  useEffect(() => {
    let cancelled = false
    agentClient
      .pairStart()
      .then(() => !cancelled && setStarted(true))
      .catch((err: Error & { fix?: string; code?: string }) => {
        if (cancelled) return
        setError(`${err.message} ${err.fix ?? ''}`.trim())
        setNotRunning(err.code === 'not_running')
      })
    return () => {
      cancelled = true
    }
  }, [])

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
