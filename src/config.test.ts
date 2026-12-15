import { describe, expect, it } from 'vitest'
import { installerUrl } from './config'

describe('installerUrl', () => {
  const page = 'https://github.com/owner/Rootline/releases'
  it('turns a GitHub releases page into the direct download of this version', () => {
    expect(installerUrl(page, '1.0.0-rc.6')).toBe('https://github.com/owner/Rootline/releases/download/v1.0.0-rc.6/Rootline-Setup-1.0.0-rc.6.exe')
    expect(installerUrl(`${page}/`, '1.2.0')).toBe('https://github.com/owner/Rootline/releases/download/v1.2.0/Rootline-Setup-1.2.0.exe')
  })
  it('keeps any other URL, an empty one, and a dev build as they are', () => {
    expect(installerUrl('https://intranet.example.com/rootline/Setup.exe', '1.0.0')).toBe('https://intranet.example.com/rootline/Setup.exe')
    expect(installerUrl('', '1.0.0')).toBe('')
    expect(installerUrl(page, '0.0.0-dev')).toBe(page)
  })
})
