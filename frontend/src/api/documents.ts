import { forChatbot } from './chatbots'
import { API_BASE, apiGet, apiRequest, type DocumentKind } from './client'

export type DocumentStatus = 'pending' | 'processing' | 'ready' | 'error'

export interface DocumentItem {
  id: string
  filename: string
  /** Lo que se muestra en las referencias y se pasa al indexar. */
  title: string
  category_id: number | null
  kind: DocumentKind
  size_bytes: number
  status: DocumentStatus
  chunk_count: number
  error: string | null
  embedding_model: string | null
  /** Troceado con el que se indexó (null si fue antes de guardarlo). */
  chunk_size_chars: number | null
  chunk_overlap_chars: number | null
  uploaded_by: string
  created_at: string
  updated_at: string
  /** Dirección web, si se añadió por ella. */
  source_url?: string | null
  /** Actualización periódica de los documentos web: última comprobación y último cambio. */
  source_checked_at?: string | null
  source_changed_at?: string | null
  /** Error de la última comprobación. */
  source_error?: string | null
  /** Comprobaciones seguidas en las que no se ha encontrado (se borra al llegar al límite). */
  source_not_found?: number
  /** Origen sincronizado del que viene (#179) y la ruta del fichero en él. */
  origin_id?: number | null
  origin_path?: string | null
  /** Resumen generado por el modelo (#64) y, si falló la última vez, el motivo. */
  summary?: string | null
  summary_error?: string | null
  /** OCR (#142): páginas con poco texto al indexarlo, cuántas se reconocieron y, si falló o
   * faltan páginas, el motivo. */
  ocr_pages?: number | null
  ocr_recognized?: number
  ocr_error?: string | null
  /** Indexado con otro modelo, troceado, preprocesado, título o categoría. */
  outdated: boolean
}

export interface Category {
  id: number
  name: string
  /** Documentos de la categoría. */
  documents: number
  /** Otros nombres con los que se reconoce en una pregunta (#94). */
  aliases?: string[]
}

export interface UploadOptions {
  /** Título: el nombre del fichero en lugar del de sus metadatos. */
  useFilename?: boolean
  categoryId?: number | null
  /** En los ZIP, la categoría de cada fichero sale de sus carpetas (#178). */
  folderCategories?: boolean
  /** Chatbot al que se añaden (sin indicarlo, el predeterminado). */
  chatbot?: string
}

export interface UploadResult {
  /** En un ZIP, la ruta del fichero dentro de él. */
  filename: string
  /** ZIP del que viene el fichero. */
  archive?: string | null
  document: DocumentItem | null
  duplicate: boolean
  error: string | null
  /** Con las categorías por carpetas (#178): la de su carpeta y si se creó al subirlo. */
  category?: string | null
  category_created?: boolean
  /** Carpeta raíz común del ZIP, omitida al sacar las categorías. */
  archive_root?: string | null
}

export interface IndexStats {
  documents: number
  chunks: number
  by_status: Partial<Record<DocumentStatus, number>>
  embedding_model: string
  /** Documentos indexados con otro modelo, troceado, preprocesado, título o categoría. */
  outdated: number
}

export const ACCEPTED_EXTENSIONS = [
  '.pdf',
  '.md',
  '.markdown',
  '.html',
  '.htm',
  '.docx',
  '.pptx',
  '.xlsx',
  '.odt',
  '.odp',
  '.ods',
  // Imágenes (#142): solo con el OCR activado.
  '.png',
  '.jpg',
  '.jpeg',
  '.tif',
  '.tiff',
  '.webp',
  '.zip',
]

export const listDocuments = (chatbot?: string) =>
  apiGet<DocumentItem[]>(forChatbot('/admin/documents', chatbot))

export const getIndexStats = (chatbot?: string) =>
  apiGet<IndexStats>(forChatbot('/admin/documents/stats', chatbot))

/** Sube un fichero: un resultado, o uno por fichero si es un ZIP. */
export async function uploadDocument(
  file: File,
  { useFilename = false, categoryId = null, folderCategories = false, chatbot }: UploadOptions = {},
): Promise<UploadResult[]> {
  const body = new FormData()
  body.append('files', file, file.name)
  if (useFilename) body.append('use_filename', 'true')
  if (folderCategories) body.append('folder_categories', 'true')
  if (categoryId !== null) body.append('category_id', String(categoryId))
  return apiRequest<UploadResult[]>(forChatbot('/admin/documents', chatbot), {
    method: 'POST',
    body,
  })
}

/** Como mucho, direcciones que se pueden añadir de una vez (igual que el servidor). */
export const MAX_URLS = 50

/** Como mucho, caracteres del título de un documento (igual que el servidor). */
export const MAX_TITLE_LENGTH = 255

/** Dirección web y, si se indica, el título que tendrá el documento (#141). */
export interface UrlEntry {
  url: string
  title: string | null
}

/**
 * Direcciones del cuadro «Direcciones web», una por línea (#141). Lo que sigue a la dirección
 * tras un espacio o un tabulador es el título: una dirección válida no lleva espacios, y así
 * se pueden pegar dos columnas de una hoja de cálculo. Sin líneas vacías ni direcciones
 * repetidas (vale el título de la primera vez que aparece).
 */
export function parseUrlLines(text: string): UrlEntry[] {
  const entries = new Map<string, string | null>()
  for (const line of text.split('\n')) {
    const [url = '', ...rest] = line.trim().split(/\s+/)
    if (url && !entries.has(url)) entries.set(url, rest.join(' ') || null)
  }
  return [...entries].map(([url, title]) => ({ url, title }))
}

/** Descarga y da de alta varias direcciones web: un resultado por dirección, en orden. */
export const addUrls = (
  urls: UrlEntry[],
  { useFilename = false, categoryId = null, chatbot }: UploadOptions = {},
) =>
  apiRequest<UploadResult[]>(forChatbot('/admin/documents/urls', chatbot), {
    method: 'POST',
    body: JSON.stringify({ urls, use_filename: useFilename, category_id: categoryId }),
  })

/** Cambia el título o la categoría (`null`: sin categoría). */
export const updateDocument = (
  id: string,
  changes: { title?: string; category_id?: number | null },
) =>
  apiRequest<DocumentItem>(`/admin/documents/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(changes),
  })

/** Acción sobre varios documentos del chatbot (#139). */
export type BulkAction = 'category' | 'reindex' | 'delete'

export interface BulkResult {
  /** Documentos cambiados, reindexados o borrados. */
  affected: number
  /** Los que no se han reindexado porque ya estaban pendientes o indexándose. */
  skipped: string[]
}

/** Cambia la categoría (`null`: sin categoría), reindexa o borra varios documentos a la vez. */
export const bulkDocuments = (
  ids: string[],
  action: BulkAction,
  { categoryId = null, chatbot }: { categoryId?: number | null; chatbot?: string } = {},
) =>
  apiRequest<BulkResult>(forChatbot('/admin/documents/bulk', chatbot), {
    method: 'POST',
    body: JSON.stringify(
      action === 'category' ? { ids, action, category_id: categoryId } : { ids, action },
    ),
  })

export const deleteDocument = (id: string) =>
  apiRequest<void>(`/admin/documents/${id}`, { method: 'DELETE' })

export const reindexDocument = (id: string) =>
  apiRequest<DocumentItem>(`/admin/documents/${id}/reindex`, { method: 'POST' })

/** Comprueba ahora si ha cambiado un documento web. */
export const refreshDocument = (id: string) =>
  apiRequest<DocumentItem>(`/admin/documents/${id}/refresh`, { method: 'POST' })

/** Reindexa todos los documentos de un chatbot. */
export const reindexChatbot = (chatbot?: string) =>
  apiRequest<{ scheduled: number }>(forChatbot('/admin/documents/reindex', chatbot), {
    method: 'POST',
  })

/** Reindexa los documentos de todos los chatbots (p. ej. al cambiar de modelo). */
export const reindexAll = () =>
  apiRequest<{ scheduled: number }>('/admin/documents/reindex?all_chatbots=true', {
    method: 'POST',
  })

export const reindexOutdated = (chatbot?: string) =>
  apiRequest<{ scheduled: number }>(forChatbot('/admin/documents/reindex-outdated', chatbot), {
    method: 'POST',
  })

export const listCategories = (chatbot?: string) =>
  apiGet<Category[]>(forChatbot('/admin/categories', chatbot))

export const createCategory = (name: string, chatbot?: string) =>
  apiRequest<Category>(forChatbot('/admin/categories', chatbot), {
    method: 'POST',
    body: JSON.stringify({ name }),
  })

export const renameCategory = (id: number, name: string, aliases?: string[]) =>
  apiRequest<Category>(`/admin/categories/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(aliases === undefined ? { name } : { name, aliases }),
  })

export const deleteCategory = (id: number) =>
  apiRequest<void>(`/admin/categories/${id}`, { method: 'DELETE' })

export const documentFileUrl = (id: string) => `${API_BASE}/admin/documents/${id}/file`
