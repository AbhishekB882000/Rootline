import { useQuery } from '@tanstack/react-query'
import type { ChargerConfig } from '@/types'
import { productsService } from '@/services'
import { Field, SuggestInput } from '@/components/ui/form'
import { queryKeys } from '@/lib/queryKeys'

/** Product / model / HW / firmware inputs with suggestions from earlier records. */
export function ChargerConfigFields({ value, onChange }: { value: ChargerConfig; onChange: (c: ChargerConfig) => void }) {
  const { data: models = [] } = useQuery({ queryKey: queryKeys.chargerModels, queryFn: () => productsService.listModels() })
  const known = models.find((m) => m.model === value.chargerModel.trim())
  const set = (patch: Partial<ChargerConfig>) => onChange({ ...value, ...patch })

  return (
    <div className="grid gap-3 sm:grid-cols-4">
      <Field label="Product" required>
        {(id) => <SuggestInput id={id} value={value.product} onChange={(product) => set({ product })} suggestions={[...new Set(models.map((m) => m.product))]} />}
      </Field>
      <Field label="Charger model" required>
        {(id) => (
          <SuggestInput
            id={id}
            value={value.chargerModel}
            suggestions={models.map((m) => m.model)}
            onChange={(chargerModel) => {
              const match = models.find((m) => m.model === chargerModel)
              set({ chargerModel, ...(match && !value.product ? { product: match.product } : {}) })
            }}
          />
        )}
      </Field>
      <Field label="HW revision" required>
        {(id) => <SuggestInput id={id} value={value.hwRevision} onChange={(hwRevision) => set({ hwRevision })} suggestions={known?.hwRevisions ?? []} />}
      </Field>
      <Field label="Firmware" required>
        {(id) => <SuggestInput id={id} value={value.firmwareVersion} onChange={(firmwareVersion) => set({ firmwareVersion })} suggestions={known?.firmwareVersions ?? []} className="font-mono" />}
      </Field>
    </div>
  )
}
