import { API_BASE, apiGet, apiRequest } from './client'

/** Grupos de la configuración editable (ver backend/app/core/runtime_config.py). */
export type ConfigGroupName =
  | 'general'
  | 'llm'
  | 'embeddings'
  | 'indexing'
  | 'ocr'
  | 'rag'
  | 'chat'
  | 'limits'
  | 'users'
  | 'audit'
  | 'web'
  | 'tls'

/** Estado de un secreto: la API nunca devuelve su valor. */
export interface SecretState {
  configured: boolean
  /** Guardado con otra clave de sesión: hay que volver a introducirlo. */
  unreadable: boolean
}

export type ConfigValue = string | number | boolean | null | SecretState

export interface ConfigGroup {
  values: Record<string, ConfigValue>
  secret_fields: string[]
  reindex_fields: string[]
  /** `env` si los valores se copiaron de las variables de entorno. */
  updated_by: string
  updated_at: string | null
}

export interface AppConfig {
  groups: Record<ConfigGroupName, ConfigGroup>
  providers: { llm: string[]; embeddings: string[] }
}

export interface ConfigSaveResult {
  group: ConfigGroupName
  config: ConfigGroup
  requires_reindex: boolean
  warnings: string[]
}

export interface ConnectionCheck {
  ok: boolean
  detail: string
}

/**
 * Cambios de un grupo. En los secretos, un texto vacío conserva el actual;
 * `clear_secrets` los quita.
 */
export type ConfigChanges = Record<string, string | number | boolean | null | string[]>

export const APP_CONFIG_KEY = ['admin', 'config'] as const

/** Valor numérico de la configuración, o `fallback` si no está disponible. */
export function configNumber(
  config: AppConfig | undefined,
  group: ConfigGroupName,
  field: string,
  fallback: number,
): number {
  const value = config?.groups[group]?.values[field]
  return typeof value === 'number' ? value : fallback
}

export const getAppConfig = () => apiGet<AppConfig>('/admin/config')

export const saveConfigGroup = (group: ConfigGroupName, changes: ConfigChanges) =>
  apiRequest<ConfigSaveResult>(`/admin/config/${group}`, {
    method: 'PUT',
    body: JSON.stringify(changes),
  })

export const checkConnection = (
  group: 'llm' | 'embeddings' | 'ocr' | 'users' | 'audit' | 'web',
  changes: ConfigChanges,
) =>
  apiRequest<ConnectionCheck>(`/admin/config/${group}/test`, {
    method: 'POST',
    body: JSON.stringify(changes),
  })

/** Modelos del servidor de un grupo, con los valores del formulario sin guardar. Si no hay
 * lista, `detail` dice por qué (el nombre se escribe a mano). */
export interface ConfigModels {
  models: string[]
  server: string | null
  detail: string | null
}

export type ModelGroupName = 'llm' | 'embeddings' | 'ocr' | 'indexing' | 'audit'

export const getConfigModels = (group: ModelGroupName, changes: ConfigChanges) =>
  apiRequest<ConfigModels>(`/admin/config/${group}/models`, {
    method: 'POST',
    body: JSON.stringify(changes),
  })

/** Versión guardada de un grupo (#165), sin los secretos. */
export interface ConfigVersion {
  id: number
  created_by: string
  created_at: string
  values: Record<string, unknown>
}

export const getConfigHistory = (group: ConfigGroupName) =>
  apiGet<ConfigVersion[]>(`/admin/config/${group}/history`)

export const restoreConfigVersion = (group: ConfigGroupName, id: number) =>
  apiRequest<ConfigSaveResult>(`/admin/config/${group}/history/${id}/restore`, { method: 'POST' })

/** Dirección del fichero de exportación (lo descarga el navegador). */
export const configExportUrl = (appearance: boolean) =>
  `${API_BASE}/admin/config/export?appearance=${appearance}&logo=${appearance}`

/** Fichero exportado: se envía tal cual para importarlo. */
export type ConfigFile = Record<string, unknown>

export interface FieldChange {
  field: string
  current: unknown
  new: unknown
}

export interface ImportGroupPreview {
  changes: FieldChange[]
  ignored: string[]
  requires_reindex: boolean
  error: string | null
}

export interface ImportPreview {
  groups: Partial<Record<ConfigGroupName, ImportGroupPreview>>
  unknown_groups: string[]
  appearance: ImportGroupPreview | null
  logo: 'unchanged' | 'changed' | 'removed' | 'added' | null
  logo_error: string | null
}

export interface ImportItemResult {
  ok: boolean
  detail: string
  warnings: string[]
  requires_reindex: boolean
}

export interface ImportResult {
  groups: Partial<Record<ConfigGroupName, ImportItemResult>>
  appearance: ImportItemResult | null
  logo: ImportItemResult | null
}

export const previewConfigImport = (file: ConfigFile) =>
  apiRequest<ImportPreview>('/admin/config/import/preview', {
    method: 'POST',
    body: JSON.stringify(file),
  })

export const importConfig = (
  file: ConfigFile,
  choice: { groups: ConfigGroupName[]; appearance: boolean; logo: boolean },
) =>
  apiRequest<ImportResult>('/admin/config/import', {
    method: 'POST',
    body: JSON.stringify({ file, ...choice }),
  })
