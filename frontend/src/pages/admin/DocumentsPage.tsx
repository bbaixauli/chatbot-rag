import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useRef, useState, type DragEvent, type FormEvent } from 'react'
import { ApiError } from '../../api/client'
import {
  ACCEPTED_EXTENSIONS,
  addUrls,
  bulkDocuments,
  deleteDocument,
  documentFileUrl,
  getIndexStats,
  listCategories,
  listDocuments,
  MAX_TITLE_LENGTH,
  MAX_URLS,
  parseUrlLines,
  reindexChatbot,
  reindexDocument,
  reindexOutdated,
  refreshDocument,
  updateDocument,
  uploadDocument,
  type BulkAction,
  type Category,
  type DocumentItem,
  type DocumentStatus,
  type UploadResult,
} from '../../api/documents'
import { listSources, SOURCES_KEY } from '../../api/sources'
import { usePageTitle } from '../../hooks/usePageTitle'
import { t } from '../../i18n/es'
import { formatBytes } from '../../utils/format'
import { useSelectedChatbot } from './chatbot'
import { CategoryManager } from './CategoryManager'
import { SourcesManager } from './SourcesManager'

const DOCUMENTS_KEY = ['admin', 'documents'] as const
const STATS_KEY = ['admin', 'documents-stats'] as const
const CATEGORIES_KEY = ['admin', 'categories'] as const
const POLL_MS = 1500

/** Valor de los selectores de categoría para «sin categoría». */
const NONE = 'none'
/** Valor del filtro para «todas las categorías». */
const ALL = 'all'

interface UploadEntry {
  key: number
  name: string
  /** `archive`: ZIP ya procesado (sus ficheros van en entradas propias). */
  state: 'uploading' | 'uploaded' | 'duplicate' | 'error' | 'archive'
  message?: string
  /** Categoría de su carpeta en un ZIP (#178). */
  detail?: string
  /** Avisos del ZIP (categorías nuevas, carpeta raíz omitida). */
  notes?: string[]
}

const resultState = (result: UploadResult): UploadEntry['state'] =>
  result.error ? 'error' : result.duplicate ? 'duplicate' : 'uploaded'

const statusStyles: Record<DocumentStatus, string> = {
  pending: 'border-borde-control bg-fondo-alt text-texto',
  processing: 'border-info bg-info-suave text-info',
  ready: 'border-exito bg-exito-suave text-exito',
  error: 'border-error bg-error-suave text-error',
}

const isAccepted = (file: File) =>
  ACCEPTED_EXTENSIONS.some((ext) => file.name.toLowerCase().endsWith(ext))

const isBusy = (documents: DocumentItem[] | undefined) =>
  documents?.some((d) => d.status === 'pending' || d.status === 'processing') ?? false

const toCategoryId = (value: string) => (value === NONE ? null : Number(value))

function CategoryOptions({ categories }: { categories: Category[] }) {
  return (
    <>
      <option value={NONE}>{t.documents.noCategory}</option>
      {categories.map((c) => (
        <option key={c.id} value={c.id}>
          {c.name}
        </option>
      ))}
    </>
  )
}

export function DocumentsPage() {
  usePageTitle(t.documents.title)
  const queryClient = useQueryClient()
  const [chatbot] = useSelectedChatbot()
  const inputRef = useRef<HTMLInputElement>(null)
  const nextKey = useRef(0)
  const optionsId = useId()
  const [uploads, setUploads] = useState<UploadEntry[]>([])
  const [dragging, setDragging] = useState(false)
  const [uploadCategory, setUploadCategory] = useState(NONE)
  const [useFilename, setUseFilename] = useState(false)
  const [folderCategories, setFolderCategories] = useState(true)
  const [filter, setFilter] = useState(ALL)
  const [editing, setEditing] = useState<string | null>(null)
  const [urlText, setUrlText] = useState('')
  const [addingUrls, setAddingUrls] = useState(false)
  const [urlError, setUrlError] = useState<string | null>(null)
  // Selección (#139): se descarta al cambiar de chatbot o de filtro (otra lista).
  const listKey = `${chatbot ?? ''}|${filter}`
  const [selection, setSelection] = useState<{ key: string; ids: Set<string> }>({
    key: listKey,
    ids: new Set(),
  })
  const [bulkCategory, setBulkCategory] = useState(NONE)
  const [bulkNotice, setBulkNotice] = useState<string | null>(null)

  const documents = useQuery({
    queryKey: [...DOCUMENTS_KEY, chatbot ?? null],
    queryFn: () => listDocuments(chatbot),
    // Mientras haya documentos en proceso, se consulta periódicamente su estado.
    refetchInterval: (query) => (isBusy(query.state.data) ? POLL_MS : false),
  })
  const busy = isBusy(documents.data)
  const stats = useQuery({
    queryKey: [...STATS_KEY, chatbot ?? null],
    queryFn: () => getIndexStats(chatbot),
    refetchInterval: busy ? POLL_MS : false,
  })
  const categories = useQuery({
    queryKey: [...CATEGORIES_KEY, chatbot ?? null],
    queryFn: () => listCategories(chatbot),
  })
  const categoryList = categories.data ?? []
  const categoryName = new Map(categoryList.map((c) => [c.id, c.name]))
  const sources = useQuery({
    queryKey: [...SOURCES_KEY, chatbot ?? null],
    queryFn: () => listSources(chatbot),
  })
  const sourceName = new Map((sources.data ?? []).map((s) => [s.id, s.name]))

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: DOCUMENTS_KEY }),
      queryClient.invalidateQueries({ queryKey: STATS_KEY }),
      queryClient.invalidateQueries({ queryKey: CATEGORIES_KEY }),
    ])

  const remove = useMutation({ mutationFn: deleteDocument, onSettled: refresh })
  const reindex = useMutation({ mutationFn: reindexDocument, onSettled: refresh })
  const reindexEverything = useMutation({
    mutationFn: () => reindexChatbot(chatbot),
    onSettled: refresh,
  })
  const reindexStale = useMutation({
    mutationFn: () => reindexOutdated(chatbot),
    onSettled: refresh,
  })
  const check = useMutation({ mutationFn: refreshDocument, onSettled: refresh })
  const bulk = useMutation({
    mutationFn: ({ ids, action }: { ids: string[]; action: BulkAction }) =>
      bulkDocuments(ids, action, { categoryId: toCategoryId(bulkCategory), chatbot }),
    onMutate: () => setBulkNotice(null),
    onSuccess: (result, { action }) => {
      setSelection({ key: listKey, ids: new Set() })
      const notices = t.documents.selection
      setBulkNotice(
        action === 'category'
          ? notices.categoryDone(result.affected)
          : action === 'reindex'
            ? notices.reindexDone(result.affected, result.skipped.length)
            : notices.deleteDone(result.affected),
      )
    },
    onSettled: refresh,
  })
  const actionFailed =
    bulk.isError ||
    remove.isError ||
    reindex.isError ||
    reindexEverything.isError ||
    reindexStale.isError ||
    check.isError

  function update(key: number, patch: Partial<UploadEntry>) {
    setUploads((list) => list.map((u) => (u.key === key ? { ...u, ...patch } : u)))
  }

  async function uploadFiles(files: File[]) {
    const options = {
      useFilename,
      categoryId: toCategoryId(uploadCategory),
      folderCategories,
      chatbot,
    }
    const entries = files.map((file) => ({ key: nextKey.current++, file }))
    setUploads((list) => [
      ...entries.map(({ key, file }) => ({
        key,
        name: file.name,
        state: 'uploading' as const,
      })),
      ...list,
    ])
    for (const { key, file } of entries) {
      if (!isAccepted(file)) {
        update(key, { state: 'error', message: t.documents.unsupported })
        continue
      }
      try {
        const results = await uploadDocument(file, options)
        const [first] = results
        if (results.length === 1 && !first.archive) {
          update(key, { state: resultState(first), message: first.error ?? undefined })
        } else {
          // ZIP: un resumen y, debajo, cada fichero.
          const uploaded = results.filter((r) => !r.error).length
          const children = results.map((result) => ({
            key: nextKey.current++,
            name: `${file.name} › ${result.filename}`,
            state: resultState(result),
            message: result.error ?? undefined,
            detail:
              result.category && !result.error
                ? t.documents.inCategory(result.category, result.category_created === true)
                : undefined,
          }))
          const created = results.filter((r) => r.category_created).map((r) => r.category!)
          const notes = [
            ...(first?.archive_root ? [t.documents.skippedRoot(first.archive_root)] : []),
            ...(created.length ? [t.documents.newCategories(created)] : []),
          ]
          setUploads((list) =>
            list.flatMap((u) =>
              u.key === key
                ? [
                    {
                      ...u,
                      state: 'archive' as const,
                      message: t.documents.archiveSummary(uploaded, results.length - uploaded),
                      notes,
                    },
                    ...children,
                  ]
                : [u],
            ),
          )
        }
      } catch (error) {
        const message =
          error instanceof ApiError && error.detail ? error.detail : t.documents.uploadFailed
        update(key, { state: 'error', message })
      }
      await refresh()
    }
  }

  async function onAddUrls(event: FormEvent) {
    event.preventDefault()
    const urls = parseUrlLines(urlText)
    if (!urls.length) return
    if (urls.length > MAX_URLS) {
      setUrlError(t.documents.urls.tooMany(MAX_URLS))
      return
    }
    const tooLong = urls.find(({ title }) => title && title.length > MAX_TITLE_LENGTH)
    if (tooLong) {
      setUrlError(t.documents.urls.titleTooLong(tooLong.url, MAX_TITLE_LENGTH))
      return
    }
    setUrlError(null)
    setAddingUrls(true)
    const entries = urls.map(({ url, title }) => ({
      key: nextKey.current++,
      name: title ? `${url} · ${title}` : url,
    }))
    setUploads((list) => [
      ...entries.map(({ key, name }) => ({ key, name, state: 'uploading' as const })),
      ...list,
    ])
    try {
      const results = await addUrls(urls, {
        useFilename,
        categoryId: toCategoryId(uploadCategory),
        chatbot,
      })
      entries.forEach(({ key }, index) => {
        const result = results[index]
        update(key, { state: resultState(result), message: result.error ?? undefined })
      })
      setUrlText('')
    } catch (error) {
      const message =
        error instanceof ApiError && error.detail ? error.detail : t.documents.uploadFailed
      for (const { key } of entries) update(key, { state: 'error', message })
    } finally {
      setAddingUrls(false)
      await refresh()
    }
  }

  function onDrop(event: DragEvent) {
    event.preventDefault()
    setDragging(false)
    void uploadFiles(Array.from(event.dataTransfer.files))
  }

  const outdated = stats.data?.outdated ?? 0
  const visible = (documents.data ?? []).filter(
    (d) =>
      filter === ALL ||
      (filter === NONE ? d.category_id === null : d.category_id === Number(filter)),
  )
  const selectedIds = selection.key === listKey ? selection.ids : new Set<string>()
  const selected = visible.filter((d) => selectedIds.has(d.id)).map((d) => d.id)
  const allSelected = visible.length > 0 && selected.length === visible.length

  function toggle(ids: string[], on: boolean) {
    const next = new Set(selectedIds)
    for (const id of ids) {
      if (on) next.add(id)
      else next.delete(id)
    }
    setSelection({ key: listKey, ids: next })
  }

  function runBulk(action: BulkAction) {
    if (
      action === 'delete' &&
      !window.confirm(t.documents.selection.confirmDelete(selected.length))
    )
      return
    bulk.mutate({ ids: selected, action })
  }

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-6">
      <section className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">{t.documents.title}</h1>
          <p className="text-sm text-texto-secundario">{t.documents.description}</p>
          {stats.data && (
            <p className="mt-1 text-sm text-texto" data-testid="index-stats">
              {t.documents.stats(stats.data.documents, stats.data.chunks)} ·{' '}
              {t.documents.model(stats.data.embedding_model)}
            </p>
          )}
          {!busy && outdated > 0 && (
            <p role="status" className="mt-1 text-sm text-aviso">
              {t.documents.outdated(outdated)}
            </p>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            disabled={busy || outdated === 0 || reindexStale.isPending}
            onClick={() => reindexStale.mutate()}
            className="btn btn-secundario"
          >
            {t.documents.reindexOutdated}
          </button>
          <button
            type="button"
            disabled={!documents.data?.length || reindexEverything.isPending}
            onClick={() => {
              if (window.confirm(t.documents.confirmReindexAll)) reindexEverything.mutate()
            }}
            className="btn btn-secundario"
          >
            {t.documents.reindexAll}
          </button>
        </div>
      </section>

      <section className="flex flex-col gap-3">
        <fieldset
          aria-describedby={`${optionsId}-hint`}
          className="flex flex-wrap items-end gap-x-6 gap-y-2"
        >
          <legend className="sr-only">{t.documents.uploadOptions}</legend>
          <label className="flex flex-col gap-1 text-sm">
            {t.documents.uploadCategory}
            <select
              value={uploadCategory}
              onChange={(e) => setUploadCategory(e.target.value)}
              className="campo text-sm"
            >
              <CategoryOptions categories={categoryList} />
            </select>
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={useFilename}
              onChange={(e) => setUseFilename(e.target.checked)}
            />
            {t.documents.useFilename}
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={folderCategories}
              aria-describedby={`${optionsId}-carpetas`}
              onChange={(e) => setFolderCategories(e.target.checked)}
            />
            {t.documents.folderCategories}
          </label>
          <p id={`${optionsId}-hint`} className="w-full text-xs text-texto-secundario">
            {t.documents.titleHint}
          </p>
          <p id={`${optionsId}-carpetas`} className="w-full text-xs text-texto-secundario">
            {t.documents.folderCategoriesHint}
          </p>
        </fieldset>
        <div
          role="region"
          aria-label={t.documents.dropzone}
          onDragOver={(e) => {
            e.preventDefault()
            setDragging(true)
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          className={`flex flex-col items-center gap-2 rounded-lg border-2 border-dashed p-6 md:p-8 text-center ${
            dragging ? 'border-marca bg-marca-suave' : 'border-borde-control bg-fondo'
          }`}
        >
          <p className="text-texto">{t.documents.dropzone}</p>
          <p className="text-xs text-texto-secundario">{t.documents.or}</p>
          <button
            type="button"
            onClick={() => inputRef.current?.click()}
            className="btn btn-primario"
          >
            {t.documents.select}
          </button>
          <input
            ref={inputRef}
            type="file"
            multiple
            hidden
            data-testid="file-input"
            accept={ACCEPTED_EXTENSIONS.join(',')}
            onChange={(e) => {
              const files = Array.from(e.target.files ?? [])
              e.target.value = ''
              if (files.length) void uploadFiles(files)
            }}
          />
        </div>
        <form onSubmit={onAddUrls} className="flex flex-col gap-2">
          <label htmlFor={`${optionsId}-urls`} className="text-sm">
            {t.documents.urls.label}
          </label>
          <textarea
            id={`${optionsId}-urls`}
            rows={3}
            value={urlText}
            onChange={(e) => setUrlText(e.target.value)}
            aria-describedby={`${optionsId}-urls-hint`}
            placeholder={t.documents.urls.placeholder}
            className="campo font-mono text-sm"
          />
          <p id={`${optionsId}-urls-hint`} className="text-xs text-texto-secundario">
            {t.documents.urls.hint}
          </p>
          {urlError && (
            <p role="alert" className="text-sm text-error">
              {urlError}
            </p>
          )}
          <button
            type="submit"
            disabled={!urlText.trim() || addingUrls}
            className="btn btn-secundario self-start"
          >
            {addingUrls ? t.documents.urls.adding : t.documents.urls.add}
          </button>
        </form>
      </section>

      {uploads.length > 0 && (
        <section aria-labelledby="uploads-title">
          <h2 id="uploads-title" className="mb-2 text-sm font-bold">
            {t.documents.uploads}
          </h2>
          <ul className="flex flex-col gap-1 text-sm">
            {uploads.map((u) => (
              <li key={u.key} data-state={u.state} className="flex flex-wrap gap-x-2">
                <span className="font-medium">{u.name}</span>
                <span className={u.state === 'error' ? 'text-error' : 'text-texto-secundario'}>
                  {u.state === 'uploading'
                    ? t.documents.uploading
                    : u.state === 'uploaded'
                      ? t.documents.uploaded
                      : u.state === 'duplicate'
                        ? t.documents.duplicate
                        : u.message}
                  {u.detail && ` ${u.detail}`}
                </span>
                {u.notes?.map((note) => (
                  <span key={note} className="w-full text-xs text-aviso">
                    {note}
                  </span>
                ))}
              </li>
            ))}
          </ul>
        </section>
      )}

      {actionFailed && (
        <p role="alert" className="text-sm text-error">
          {t.documents.actionError}
        </p>
      )}

      <section className="flex flex-col gap-3">
        {categoryList.length > 0 && (
          <label className="flex items-center gap-2 self-start text-sm">
            {t.documents.filter}
            <select
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              className="campo text-sm"
            >
              <option value={ALL}>{t.documents.allCategories}</option>
              <CategoryOptions categories={categoryList} />
            </select>
          </label>
        )}
        <p role="status" className="text-sm">
          {bulkNotice}
        </p>
        {selected.length > 0 && (
          <div
            role="group"
            aria-label={t.documents.selection.label}
            className="flex flex-wrap items-center gap-3 rounded-lg border border-borde bg-fondo-alt px-3 py-2"
          >
            <p className="text-sm font-medium">{t.documents.selection.count(selected.length)}</p>
            <label className="flex items-center gap-2 text-sm">
              {t.documents.selection.category}
              <select
                value={bulkCategory}
                onChange={(e) => setBulkCategory(e.target.value)}
                className="campo text-sm"
              >
                <CategoryOptions categories={categoryList} />
              </select>
            </label>
            <button
              type="button"
              disabled={bulk.isPending}
              onClick={() => runBulk('category')}
              className="btn btn-secundario"
            >
              {t.documents.selection.applyCategory}
            </button>
            <button
              type="button"
              disabled={bulk.isPending}
              onClick={() => runBulk('reindex')}
              className="btn btn-secundario"
            >
              {t.documents.selection.reindex}
            </button>
            <button
              type="button"
              disabled={bulk.isPending}
              onClick={() => runBulk('delete')}
              className="btn btn-peligro"
            >
              {t.documents.selection.delete}
            </button>
            <button
              type="button"
              onClick={() => setSelection({ key: listKey, ids: new Set() })}
              className="btn btn-terciario"
            >
              {t.documents.selection.clear}
            </button>
          </div>
        )}
        {documents.isPending ? (
          <p className="text-texto-secundario">{t.common.loading}</p>
        ) : documents.isError ? (
          <p role="alert" className="text-error">
            {t.documents.loadError}
          </p>
        ) : documents.data.length === 0 ? (
          <p className="text-texto-secundario">{t.documents.empty}</p>
        ) : visible.length === 0 ? (
          <p className="text-texto-secundario">{t.documents.emptyFilter}</p>
        ) : (
          <div
            role="region"
            aria-label={t.documents.tableCaption}
            tabIndex={0}
            className="overflow-x-auto rounded-lg border border-borde bg-fondo"
          >
            <table className="w-full text-left text-sm">
              <caption className="sr-only">{t.documents.tableCaption}</caption>
              <thead className="bg-fondo-alt text-texto-secundario">
                <tr>
                  <th scope="col" className="w-0 px-3 py-2">
                    <input
                      type="checkbox"
                      aria-label={t.documents.selectAll}
                      checked={allSelected}
                      ref={(el) => {
                        if (el) el.indeterminate = selected.length > 0 && !allSelected
                      }}
                      onChange={(e) =>
                        toggle(
                          visible.map((d) => d.id),
                          e.target.checked,
                        )
                      }
                    />
                  </th>
                  {Object.values(t.documents.columns).map((label) => (
                    <th key={label} scope="col" className="px-3 py-2 font-medium">
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {visible.map((d) =>
                  editing === d.id ? (
                    <EditRow
                      key={d.id}
                      document={d}
                      categories={categoryList}
                      onClose={() => setEditing(null)}
                      onSaved={async () => {
                        setEditing(null)
                        await refresh()
                      }}
                    />
                  ) : (
                    <tr key={d.id} className="border-t border-borde align-top">
                      <td className="px-3 py-2">
                        <input
                          type="checkbox"
                          aria-label={t.documents.selectDocument(d.title)}
                          checked={selectedIds.has(d.id)}
                          onChange={(e) => toggle([d.id], e.target.checked)}
                          className="mt-1"
                        />
                      </td>
                      <td className="px-3 py-2">
                        {/* Ancho máximo: los nombres largos se recortan (texto completo en
                            `title`) para que las acciones queden a la vista (#139). */}
                        <div className="max-w-80">
                          <TitleEditor document={d} onSaved={refresh} />
                          {d.source_url ? (
                            <SourceStatus document={d} url={d.source_url} />
                          ) : d.origin_id != null ? (
                            <OriginStatus document={d} name={sourceName.get(d.origin_id)} />
                          ) : (
                            d.title !== d.filename && (
                              <p
                                title={d.filename}
                                className="truncate text-xs text-texto-secundario"
                              >
                                {d.filename}
                              </p>
                            )
                          )}
                        </div>
                      </td>
                      <td className="px-3 py-2">
                        {d.category_id === null ? '—' : categoryName.get(d.category_id)}
                      </td>
                      <td className="px-3 py-2">{t.documents.kinds[d.kind]}</td>
                      <td className="px-3 py-2 whitespace-nowrap">{formatBytes(d.size_bytes)}</td>
                      <td className="px-3 py-2">
                        <span
                          className={`rounded border px-2 py-0.5 text-xs ${statusStyles[d.status]}`}
                        >
                          {t.documents.status[d.status]}
                        </span>
                        {d.outdated && (
                          <p className="mt-1 text-xs text-aviso">{t.documents.outdatedBadge}</p>
                        )}
                        {!!d.ocr_recognized && (
                          <p className="mt-1 text-xs text-texto-secundario">
                            {t.documents.ocrRecognized(d.ocr_recognized)}
                          </p>
                        )}
                        {d.ocr_error && d.status === 'ready' && (
                          <p className="mt-1 text-xs text-aviso">
                            {t.documents.ocrError(d.ocr_error)}
                          </p>
                        )}
                        {d.error && <p className="mt-1 text-xs text-error">{d.error}</p>}
                      </td>
                      <td className="px-3 py-2">{d.status === 'ready' ? d.chunk_count : '—'}</td>
                      <td className="px-3 py-2 whitespace-nowrap">
                        {new Date(d.created_at).toLocaleString('es-ES', {
                          dateStyle: 'short',
                          timeStyle: 'short',
                        })}
                      </td>
                      <td className="px-3 py-2">
                        <div className="flex gap-2">
                          <a
                            href={documentFileUrl(d.id)}
                            download={d.filename}
                            aria-label={t.documents.download(d.title)}
                            className="btn btn-secundario"
                          >
                            {t.documents.downloadShort}
                          </a>
                          {d.source_url && (
                            <button
                              type="button"
                              aria-label={`${t.documents.refresh}: ${d.title}`}
                              disabled={d.status === 'pending' || d.status === 'processing'}
                              onClick={() => check.mutate(d.id)}
                              className="btn btn-secundario"
                            >
                              {t.documents.refresh}
                            </button>
                          )}
                          <button
                            type="button"
                            aria-label={`${t.documents.edit}: ${d.title}`}
                            onClick={() => setEditing(d.id)}
                            className="btn btn-secundario"
                          >
                            {t.documents.edit}
                          </button>
                          <button
                            type="button"
                            aria-label={`${t.documents.reindex}: ${d.title}`}
                            disabled={d.status === 'pending' || d.status === 'processing'}
                            onClick={() => reindex.mutate(d.id)}
                            className="btn btn-secundario"
                          >
                            {t.documents.reindex}
                          </button>
                          <button
                            type="button"
                            aria-label={`${t.documents.delete}: ${d.title}`}
                            onClick={() => {
                              if (window.confirm(t.documents.confirmDelete(d.title))) {
                                remove.mutate(d.id)
                              }
                            }}
                            className="btn btn-peligro"
                          >
                            {t.documents.delete}
                          </button>
                        </div>
                      </td>
                    </tr>
                  ),
                )}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <CategoryManager chatbot={chatbot} categories={categoryList} onChanged={refresh} />
      <SourcesManager chatbot={chatbot} categories={categoryList} onChanged={refresh} />
    </div>
  )
}

const formatDate = (value: string) =>
  new Date(value).toLocaleString('es-ES', { dateStyle: 'short', timeStyle: 'short' })

/** Origen sincronizado de un documento (#179): de cuál viene, su ruta y si falta. */
function OriginStatus({ document, name }: { document: DocumentItem; name?: string }) {
  const notFound = document.source_not_found ?? 0
  return (
    <>
      <p title={document.origin_path ?? undefined} className="truncate text-xs">
        {name ? `${t.sources.origin(name)}: ` : ''}
        {document.origin_path}
      </p>
      {document.source_error && (
        <p className="text-xs text-aviso">
          {notFound > 0 ? t.documents.notFound(notFound) : document.source_error}
        </p>
      )}
    </>
  )
}

/** Dirección de un documento web y estado de su actualización periódica. */
function SourceStatus({ document, url }: { document: DocumentItem; url: string }) {
  const dates = [
    document.source_checked_at && t.documents.checked(formatDate(document.source_checked_at)),
    document.source_changed_at && t.documents.changed(formatDate(document.source_changed_at)),
  ].filter(Boolean)
  const notFound = document.source_not_found ?? 0
  return (
    <>
      <p title={url} className="truncate text-xs">
        <a
          href={url}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={t.documents.openUrl(url)}
        >
          {url}
        </a>
      </p>
      {dates.length > 0 && <p className="text-xs text-texto-secundario">{dates.join(' · ')}</p>}
      {document.source_error && (
        <p className="text-xs text-aviso">
          {notFound > 0 ? t.documents.notFound(notFound) : document.source_error}
        </p>
      )}
    </>
  )
}

/** Título del documento: al pulsarlo se convierte en un campo para cambiarlo (#139). */
function TitleEditor({
  document,
  onSaved,
}: {
  document: DocumentItem
  onSaved: () => Promise<unknown>
}) {
  const hintId = useId()
  const [editing, setEditing] = useState(false)
  const [title, setTitle] = useState(document.title)
  const button = useRef<HTMLButtonElement>(null)
  const returnFocus = useRef(false)
  const save = useMutation({
    mutationFn: () => updateDocument(document.id, { title: title.trim() }),
    onSuccess: async () => {
      await onSaved()
      close()
    },
  })

  useEffect(() => {
    // Al terminar de editar, el foco vuelve al título.
    if (!editing && returnFocus.current) {
      returnFocus.current = false
      button.current?.focus()
    }
  }, [editing])

  function open() {
    setTitle(document.title)
    save.reset()
    setEditing(true)
  }

  function close() {
    returnFocus.current = true
    setEditing(false)
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    if (!title.trim() || save.isPending) return
    if (title.trim() === document.title) close()
    else save.mutate()
  }

  if (!editing) {
    return (
      <button
        ref={button}
        type="button"
        title={document.title}
        aria-label={t.documents.editTitle(document.title)}
        onClick={open}
        className="block max-w-full cursor-text truncate text-left font-medium hover:underline"
      >
        {document.title}
      </button>
    )
  }
  return (
    <form
      onSubmit={onSubmit}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.preventDefault()
          close()
        }
      }}
      className="flex flex-col gap-1"
    >
      <input
        value={title}
        maxLength={255}
        autoFocus
        aria-label={t.documents.newTitle(document.title)}
        aria-describedby={hintId}
        aria-invalid={!title.trim()}
        onChange={(e) => setTitle(e.target.value)}
        className="campo w-full text-sm"
      />
      <span id={hintId} className="text-xs text-texto-secundario">
        {t.documents.titleEditHint}
      </span>
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={!title.trim() || save.isPending}
          className="btn btn-primario"
        >
          {t.documents.save}
        </button>
        <button type="button" onClick={close} className="btn btn-secundario">
          {t.documents.cancel}
        </button>
      </div>
      {save.isError && (
        <p role="alert" className="text-xs text-error">
          {save.error instanceof ApiError && save.error.detail
            ? save.error.detail
            : t.documents.actionError}
        </p>
      )}
    </form>
  )
}

interface EditRowProps {
  document: DocumentItem
  categories: Category[]
  onClose: () => void
  onSaved: () => Promise<unknown>
}

/** Fila de la tabla en edición: título y categoría. */
function EditRow({ document, categories, onClose, onSaved }: EditRowProps) {
  const id = useId()
  const [title, setTitle] = useState(document.title)
  const [category, setCategory] = useState(
    document.category_id === null ? NONE : String(document.category_id),
  )
  const save = useMutation({
    mutationFn: () =>
      updateDocument(document.id, { title: title.trim(), category_id: toCategoryId(category) }),
    onSuccess: onSaved,
  })

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    if (title.trim()) save.mutate()
  }

  return (
    <tr className="border-t border-borde bg-fondo-alt align-top">
      <td colSpan={Object.keys(t.documents.columns).length + 1} className="px-3 py-3">
        <form
          onSubmit={onSubmit}
          onKeyDown={(e) => {
            if (e.key === 'Escape') onClose()
          }}
          aria-label={t.documents.editing(document.title)}
          className="flex flex-wrap items-end gap-3"
        >
          <div className="flex min-w-64 grow flex-col gap-1">
            <label htmlFor={`${id}-title`}>{t.documents.titleLabel}</label>
            <input
              id={`${id}-title`}
              value={title}
              maxLength={255}
              autoFocus
              aria-describedby={`${id}-file`}
              onChange={(e) => setTitle(e.target.value)}
              className="campo"
            />
            <span id={`${id}-file`} className="text-xs break-all text-texto-secundario">
              {t.documents.fileLabel(document.filename)}
            </span>
          </div>
          <button
            type="button"
            disabled={title === document.filename}
            onClick={() => setTitle(document.filename)}
            className="btn btn-terciario"
          >
            {t.documents.titleFromFilename}
          </button>
          <label className="flex flex-col gap-1">
            {t.documents.categoryLabel}
            <select
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              className="campo"
            >
              <CategoryOptions categories={categories} />
            </select>
          </label>
          <div className="flex gap-2">
            <button
              type="submit"
              disabled={!title.trim() || save.isPending}
              className="btn btn-primario"
            >
              {t.documents.save}
            </button>
            <button type="button" onClick={onClose} className="btn btn-secundario">
              {t.documents.cancel}
            </button>
          </div>
          <p className="w-full text-xs text-texto-secundario">{t.documents.editHint}</p>
          {document.summary && (
            <p className="w-full text-sm">
              <span className="font-medium">{t.documents.summaryLabel}:</span> {document.summary}
            </p>
          )}
          {document.summary_error && (
            <p className="w-full text-xs text-aviso">
              {t.documents.summaryError(document.summary_error)}
            </p>
          )}
          {save.isError && (
            <p role="alert" className="w-full text-sm text-error">
              {save.error instanceof ApiError && save.error.detail
                ? save.error.detail
                : t.documents.actionError}
            </p>
          )}
        </form>
      </td>
    </tr>
  )
}
