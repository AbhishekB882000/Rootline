import { describe, expect, it } from 'vitest'
import type { AgentState } from './agentClient'
import { START_AGENT_LINK, startLocalAgent } from './startAgent'

const noWait = () => Promise.resolve()

describe('startLocalAgent', () => {
  it('opens the start link once and resolves when the agent answers', async () => {
    const opened: string[] = []
    const states: AgentState[] = [{ kind: 'not_running' }, { kind: 'not_running' }, { kind: 'not_paired', host: 'PC1', version: '1.0.0' }]
    const s = await startLocalAgent({ open: (u) => opened.push(u), health: async () => states.shift()!, sleep: noWait })
    expect(opened).toEqual([START_AGENT_LINK])
    expect(s).toEqual({ kind: 'not_paired', host: 'PC1', version: '1.0.0' })
  })

  it('gives up with null when nothing answers in time', async () => {
    let calls = 0
    const s = await startLocalAgent({
      open: () => {},
      health: async () => (calls++, { kind: 'not_running' }),
      sleep: noWait,
      timeoutMs: 6_000,
      everyMs: 1_500,
    })
    expect(s).toBeNull()
    expect(calls).toBe(4)
  })
})
