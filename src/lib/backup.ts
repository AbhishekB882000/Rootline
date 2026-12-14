import { dataService } from '@/services'

/** Downloads every record as one JSON file (user menu, and the NOT SAVED banner). */
export async function downloadBackup(): Promise<void> {
  const json = await dataService.exportJson()
  const url = URL.createObjectURL(new Blob([json], { type: 'application/json' }))
  const a = document.createElement('a')
  a.href = url
  a.download = `rootline-backup-${new Date().toISOString().slice(0, 10)}.json`
  a.click()
  URL.revokeObjectURL(url)
}
