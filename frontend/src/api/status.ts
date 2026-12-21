import { apiGet, apiRequest } from './client'

/** Estado de la instalación (#162). */
export type ServiceStatus = 'ok' | 'error'

export interface InstallationStatus {
  ok: boolean
  services: { database: ServiceStatus; vector_store: ServiceStatus; embeddings: ServiceStatus }
  indexing: {
    documents: number
    pending: number
    processing: number
    error: number
    outdated: number
  }
  storage: {
    kind: 'local' | 's3'
    location: string
    data_dir: string
    free_bytes: number | null
    total_bytes: number | null
    low_disk: boolean
    /** Tamaño máximo de subida (MB) y límite de las peticiones del proxy (#162). */
    upload_max_mb: number
    proxy_limit_bytes: number | null
    upload_exceeds_proxy: boolean
  }
  version: {
    app: string
    database_revision: string | null
    head_revision: string | null
    up_to_date: boolean
  }
}

/** Revisión de los originales (#149). */
export interface UploadsReport {
  stale_temps: number
  orphans: number
  missing: { id: string; filename: string }[]
  missing_count: number
  removable: number
}

export const STATUS_KEY = ['admin', 'status'] as const

/** Con `refresh`, el índice y los embeddings se comprueban de nuevo (no los guardados). */
export const getStatus = (refresh = false) =>
  apiGet<InstallationStatus>(`/admin/status${refresh ? '?refresh=true' : ''}`)

export const checkUploads = () =>
  apiRequest<UploadsReport>('/admin/status/uploads', { method: 'POST' })

export const cleanUploads = () =>
  apiRequest<{ removed: number }>('/admin/status/uploads/clean', { method: 'POST' })
