import { forChatbot } from './chatbots'
import { apiGet, apiRequest } from './client'

/** Orígenes sincronizados de documentos (#179): carpetas que se revisan periódicamente. */
export type SourceKind = 'smb' | 'webdav' | 'local'
export type CategoryMode = 'folders' | 'fixed' | 'none'

export interface SyncStats {
  files: number
  added: number
  updated: number
  moved: number
  missing: number
  removed: number
  duplicates: number
  unsupported: number
  errors: { path: string; error: string }[]
}

export interface DocumentSource {
  id: number
  name: string
  kind: SourceKind
  location: string
  username: string | null
  password_set: boolean
  recursive: boolean
  category_mode: CategoryMode
  category_id: number | null
  use_filename: boolean
  enabled: boolean
  interval_hours: number
  /** Revisión en cola o en curso. */
  syncing: boolean
  last_sync_at: string | null
  last_error: string | null
  last_stats: SyncStats | null
  documents: number
  created_by: string
  created_at: string
}

export interface SourceForm {
  name: string
  kind: SourceKind
  location: string
  username: string | null
  /** Vacía: se conserva la guardada. */
  password?: string
  clear_password?: boolean
  recursive: boolean
  category_mode: CategoryMode
  category_id: number | null
  use_filename: boolean
  enabled: boolean
  interval_hours: number
}

export interface SourceTest {
  ok: boolean
  detail: string
  files: string[]
  total: number
}

export const SOURCES_KEY = ['admin', 'sources'] as const

export const listSources = (chatbot?: string) =>
  apiGet<DocumentSource[]>(forChatbot('/admin/sources', chatbot))

export const createSource = (form: SourceForm, chatbot?: string) =>
  apiRequest<DocumentSource>(forChatbot('/admin/sources', chatbot), {
    method: 'POST',
    body: JSON.stringify(form),
  })

export const updateSource = (id: number, form: Partial<SourceForm>, chatbot?: string) =>
  apiRequest<DocumentSource>(forChatbot(`/admin/sources/${id}`, chatbot), {
    method: 'PATCH',
    body: JSON.stringify(form),
  })

export const deleteSource = (id: number, deleteDocuments: boolean, chatbot?: string) =>
  apiRequest<void>(
    forChatbot(`/admin/sources/${id}${deleteDocuments ? '?delete_documents=true' : ''}`, chatbot),
    { method: 'DELETE' },
  )

/** Lista los ficheros con los valores del formulario, sin guardarlos (con `id`, la
 * contraseña guardada si no se escribe otra). */
export const testSource = (form: SourceForm & { id?: number }, chatbot?: string) =>
  apiRequest<SourceTest>(forChatbot('/admin/sources/test', chatbot), {
    method: 'POST',
    body: JSON.stringify(form),
  })

export const syncSource = (id: number, chatbot?: string) =>
  apiRequest<{ queued: boolean }>(forChatbot(`/admin/sources/${id}/sync`, chatbot), {
    method: 'POST',
  })
