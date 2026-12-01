import type { ChargerConfig } from '@/types'
import { db, respond } from './db'

export interface ChargerModelInfo {
  product: string
  model: string
  hwRevisions: string[]
  firmwareVersions: string[]
}

const sorted = (values: Iterable<string>) => [...new Set(values)].filter(Boolean).sort()

/**
 * Product catalogue learned from the records entered so far (issues, runs, field and production cases).
 * Used for suggestions only; any new product, model, HW revision or firmware can be typed in.
 */
export const productsService = {
  listModels(): Promise<ChargerModelInfo[]> {
    const configs: ChargerConfig[] = [...db.issues, ...db.testExecutions, ...db.fieldCases, ...db.productionCases]
    const byModel = new Map<string, ChargerConfig[]>()
    for (const c of configs) if (c.chargerModel) byModel.set(c.chargerModel, [...(byModel.get(c.chargerModel) ?? []), c])
    return respond(
      [...byModel.entries()]
        .map(([model, list]) => ({
          product: list[0].product,
          model,
          hwRevisions: sorted(list.map((c) => c.hwRevision)),
          firmwareVersions: sorted(list.map((c) => c.firmwareVersion)),
        }))
        .sort((a, b) => a.model.localeCompare(b.model)),
    )
  },

  /** Distinct owners across issues, for filters and assignment. */
  listOwners(): Promise<string[]> {
    return respond(sorted(db.issues.map((i) => i.owner)))
  },
}
