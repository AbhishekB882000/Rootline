/**
 * localStorage wrappers. The read and preference functions never throw (private mode, blocked
 * storage); writeCritical does, so a record that wasn't saved is never reported as saved.
 */
export function readStored<T extends string>(key: string, allowed: readonly T[], fallback: T): T {
  try {
    const value = localStorage.getItem(key)
    return allowed.includes(value as T) ? (value as T) : fallback
  } catch {
    return fallback
  }
}

export function readStoredText(key: string): string {
  try {
    return localStorage.getItem(key) ?? ''
  } catch {
    return ''
  }
}

export function readStoredJson<T>(key: string, isValid: (v: unknown) => v is T, fallback: T): T {
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return fallback
    const parsed: unknown = JSON.parse(raw)
    return isValid(parsed) ? parsed : fallback
  } catch {
    return fallback
  }
}

/**
 * Save a preference (theme, sidebar, filters). Returns false when the browser refused
 * (private mode, storage full or blocked): the preference just won't persist.
 * Records are not preferences: save those with writeCritical.
 */
export function writeStored(key: string, value: string): boolean {
  try {
    localStorage.setItem(key, value)
    return true
  } catch {
    return false
  }
}

/** The browser refused to save data that must not be lost [A5-001]. */
export class StorageWriteError extends Error {
  readonly key: string
  /** What the user can do about it; the UI shows this next to the message. */
  readonly fix: string

  constructor(key: string, cause: unknown) {
    const full = cause instanceof DOMException && (cause.name === 'QuotaExceededError' || cause.code === 22)
    super(full ? 'Browser storage is full: this change was not saved.' : 'The browser refused to save this change.', { cause })
    this.name = 'StorageWriteError'
    this.key = key
    this.fix = full
      ? 'Save a backup (user menu > Export backup), then remove old attachments or records and try again.'
      : 'Leave private browsing, or allow this site to store data, and try again.'
  }
}

/** Save data that must not be lost. Throws StorageWriteError instead of failing silently. */
export function writeCritical(key: string, value: string): void {
  try {
    localStorage.setItem(key, value)
  } catch (cause) {
    throw new StorageWriteError(key, cause)
  }
}
