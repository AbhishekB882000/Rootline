import type { ChargerConfig } from '@/types'

export const EMPTY_CONFIG: ChargerConfig = { product: '', chargerModel: '', hwRevision: '', firmwareVersion: '' }

export const isConfigComplete = (c: ChargerConfig) => Boolean(c.product.trim() && c.chargerModel.trim() && c.hwRevision.trim() && c.firmwareVersion.trim())

export const trimConfig = (c: ChargerConfig): ChargerConfig => ({
  product: c.product.trim(),
  chargerModel: c.chargerModel.trim(),
  hwRevision: c.hwRevision.trim(),
  firmwareVersion: c.firmwareVersion.trim(),
})
