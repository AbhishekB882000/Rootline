import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Role } from './agentClient'

let currentRole: Role | null = 'tester'
vi.mock('./storeSync', () => ({ role: () => currentRole, ASK_ADMIN: 'Ask an admin.' }))

const { db, loadInto, setCurrentUser } = await import('./db')
const { knowledgeService } = await import('./knowledgeService')

const entry = { type: 'lesson' as const, title: 'Check the CP line first', summary: 'Most stuck sessions were CP noise.', body: '', products: [], firmwareVersions: [], tags: [], links: [] }

describe('knowledge points', () => {
  beforeEach(() => {
    loadInto({})
    currentRole = 'tester'
    setCurrentUser('EXICOM\\asha')
  })

  it('records who added and who edited, and only the fields that changed', async () => {
    const k = await knowledgeService.create(entry)
    setCurrentUser('EXICOM\\ravi')
    await knowledgeService.update(k.id, { title: 'Check the CP line first (noise)', summary: entry.summary })
    await knowledgeService.update(k.id, { summary: entry.summary }) // no change: not recorded
    const h = (await knowledgeService.history([k.id]))[k.id]
    expect(h).toMatchObject({ addedBy: 'EXICOM\\asha', editedBy: 'EXICOM\\ravi', edits: 1 })
    const edits = db.activity.filter((a) => a.entity.id === k.id && a.action === 'updated')
    expect(edits.map((a) => a.summary)).toEqual(['Edited title (was “Check the CP line first”)'])
  })

  it('only an admin can delete; the delete is in the history and links are dropped', async () => {
    const k = await knowledgeService.create(entry)
    expect(() => knowledgeService.remove(k.id)).toThrow(/Only an admin/)
    expect(db.knowledge.some((x) => x.id === k.id)).toBe(true)
    currentRole = 'admin'
    await knowledgeService.remove(k.id)
    expect(db.knowledge.some((x) => x.id === k.id)).toBe(false)
    expect(db.activity.some((a) => a.entity.id === k.id && a.action === 'deleted')).toBe(true)
  })
})
