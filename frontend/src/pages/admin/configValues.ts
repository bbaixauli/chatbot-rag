import type { ConfigGroupName } from '../../api/config'
import { t } from '../../i18n/es'

/** Utilidades del historial y la importación de la configuración (#165). */

export const configHistoryKey = (group: ConfigGroupName) =>
  ['admin', 'config-history', group] as const

/** Nombre de un campo en la administración (o su clave, si no tiene texto). */
export function fieldLabel(group: ConfigGroupName, field: string): string {
  const fields = t.config.groups[group].fields as Record<string, string>
  return fields[field] ?? field
}

/** Un valor de la configuración tal como se muestra en las diferencias. */
export function formatValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return t.config.values.empty
  if (typeof value === 'boolean') return value ? t.config.values.yes : t.config.values.no
  if (Array.isArray(value)) return value.length ? value.join(', ') : t.config.values.empty
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value as string | number)
}
