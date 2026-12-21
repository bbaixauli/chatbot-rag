import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useRef, useState, type FormEvent } from 'react'
import { ApiError } from '../../api/client'
import type { Category } from '../../api/documents'
import {
  createSource,
  deleteSource,
  listSources,
  SOURCES_KEY,
  syncSource,
  testSource,
  updateSource,
  type CategoryMode,
  type DocumentSource,
  type SourceForm,
  type SourceKind,
} from '../../api/sources'
import { t } from '../../i18n/es'

interface Props {
  chatbot?: string
  categories: Category[]
  /** Se llama tras cualquier cambio (los orígenes añaden y borran documentos). */
  onChanged: () => Promise<unknown>
}

const POLL_MS = 2000
const NONE = ''

const errorText = (error: unknown) =>
  error instanceof ApiError && error.detail ? error.detail : t.sources.error

const formatDate = (value: string) =>
  new Date(value).toLocaleString('es-ES', { dateStyle: 'short', timeStyle: 'short' })

const EMPTY: SourceForm = {
  name: '',
  kind: 'smb',
  location: '',
  username: null,
  password: '',
  recursive: true,
  category_mode: 'folders',
  category_id: null,
  use_filename: false,
  enabled: true,
  interval_hours: 24,
}

const formOf = (source: DocumentSource): SourceForm => ({
  name: source.name,
  kind: source.kind,
  location: source.location,
  username: source.username,
  password: '',
  recursive: source.recursive,
  category_mode: source.category_mode,
  category_id: source.category_id,
  use_filename: source.use_filename,
  enabled: source.enabled,
  interval_hours: source.interval_hours,
})

/** Orígenes sincronizados de documentos (#179): alta, edición, revisión y borrado. */
export function SourcesManager({ chatbot, categories, onChanged }: Props) {
  const queryClient = useQueryClient()
  const [editing, setEditing] = useState<DocumentSource | 'new' | null>(null)
  const [removing, setRemoving] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const sources = useQuery({
    queryKey: [...SOURCES_KEY, chatbot ?? null],
    queryFn: () => listSources(chatbot),
    // Mientras se revisa alguno, para ver el resultado (y los documentos nuevos).
    refetchInterval: (query) => (query.state.data?.some((s) => s.syncing) ? POLL_MS : false),
  })
  const list = sources.data ?? []
  const syncingNow = list.some((s) => s.syncing)

  const refresh = async () => {
    setError(null)
    await queryClient.invalidateQueries({ queryKey: SOURCES_KEY })
    await onChanged()
  }
  const sync = useMutation({
    mutationFn: (id: number) => syncSource(id, chatbot),
    onSuccess: refresh,
    onError: (e) => setError(errorText(e)),
  })
  const remove = useMutation({
    mutationFn: ({ id, documents }: { id: number; documents: boolean }) =>
      deleteSource(id, documents, chatbot),
    onSuccess: async () => {
      setRemoving(null)
      await refresh()
    },
    onError: (e) => setError(errorText(e)),
  })

  // Al terminar una revisión, los documentos han cambiado.
  const wasSyncing = useRef(false)
  useEffect(() => {
    if (wasSyncing.current && !syncingNow) void onChanged()
    wasSyncing.current = syncingNow
  }, [syncingNow, onChanged])

  return (
    <section aria-labelledby="sources-title" className="flex flex-col gap-3">
      <div>
        <h2 id="sources-title" className="text-lg font-bold">
          {t.sources.title}
        </h2>
        <p className="text-sm text-texto-secundario">{t.sources.description}</p>
      </div>
      {error && (
        <p role="alert" className="text-sm text-error">
          {error}
        </p>
      )}
      {list.length === 0 && editing === null && (
        <p className="text-sm text-texto-secundario">{t.sources.empty}</p>
      )}
      {list.length > 0 && (
        <ul aria-label={t.sources.title} className="flex flex-col gap-2">
          {list.map((source) =>
            editing !== 'new' && editing?.id === source.id ? (
              <li key={source.id}>
                <SourceEditor
                  chatbot={chatbot}
                  categories={categories}
                  source={source}
                  onDone={async () => {
                    setEditing(null)
                    await refresh()
                  }}
                  onCancel={() => setEditing(null)}
                />
              </li>
            ) : (
              <li
                key={source.id}
                className="flex flex-col gap-1 rounded border border-borde p-3 text-sm"
              >
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <div>
                    <span className="font-medium">{source.name}</span>{' '}
                    <span className="text-texto-secundario">
                      · {t.sources.kinds[source.kind]} · {source.location} ·{' '}
                      {t.sources.documents(source.documents)}
                    </span>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      className="btn btn-secundario text-sm"
                      disabled={source.syncing}
                      onClick={() => sync.mutate(source.id)}
                    >
                      {source.syncing ? t.sources.syncing : t.sources.sync}
                    </button>
                    <button
                      type="button"
                      className="btn btn-secundario text-sm"
                      aria-label={t.sources.edit(source.name)}
                      onClick={() => setEditing(source)}
                    >
                      {t.sources.editShort}
                    </button>
                    <button
                      type="button"
                      className="btn btn-secundario text-sm"
                      onClick={() => setRemoving(source.id)}
                    >
                      {t.sources.remove}
                    </button>
                  </div>
                </div>
                <SyncStatus source={source} />
                {removing === source.id && (
                  <div
                    role="group"
                    aria-label={t.sources.confirmRemove(source.name, source.documents)}
                    className="flex flex-wrap items-center gap-2 rounded bg-fondo-alt p-2"
                  >
                    <span>{t.sources.confirmRemove(source.name, source.documents)}</span>
                    {source.documents > 0 && (
                      <button
                        type="button"
                        className="btn btn-secundario text-sm"
                        disabled={remove.isPending}
                        onClick={() => remove.mutate({ id: source.id, documents: true })}
                      >
                        {t.sources.removeWithDocuments}
                      </button>
                    )}
                    <button
                      type="button"
                      className="btn btn-secundario text-sm"
                      disabled={remove.isPending}
                      onClick={() => remove.mutate({ id: source.id, documents: false })}
                    >
                      {source.documents > 0 ? t.sources.removeKeepDocuments : t.sources.remove}
                    </button>
                    <button
                      type="button"
                      className="btn btn-secundario text-sm"
                      onClick={() => setRemoving(null)}
                    >
                      {t.sources.cancel}
                    </button>
                  </div>
                )}
              </li>
            ),
          )}
        </ul>
      )}
      {editing === 'new' ? (
        <SourceEditor
          chatbot={chatbot}
          categories={categories}
          onDone={async () => {
            setEditing(null)
            await refresh()
          }}
          onCancel={() => setEditing(null)}
        />
      ) : (
        <div>
          <button type="button" className="btn btn-secundario" onClick={() => setEditing('new')}>
            {t.sources.add}
          </button>
        </div>
      )}
    </section>
  )
}

function SyncStatus({ source }: { source: DocumentSource }) {
  const stats = source.last_stats
  return (
    <div className="flex flex-col gap-0.5 text-xs text-texto-secundario">
      {!source.enabled && <p>{t.sources.disabled}</p>}
      {source.last_sync_at ? (
        <p>
          {t.sources.lastSync(formatDate(source.last_sync_at))}
          {stats && !source.last_error && `: ${t.sources.stats(stats)}`}
        </p>
      ) : (
        !source.syncing && <p>{t.sources.never}</p>
      )}
      {source.last_error && <p className="text-error">{source.last_error}</p>}
      {stats && stats.errors.length > 0 && (
        <details>
          <summary className="cursor-pointer text-aviso">
            {t.sources.fileErrors(stats.errors.length)}
          </summary>
          <ul className="ml-4 list-disc">
            {stats.errors.map((item) => (
              <li key={item.path}>
                {item.path}: {item.error}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}

function SourceEditor(props: {
  chatbot?: string
  categories: Category[]
  source?: DocumentSource
  onDone: () => Promise<void>
  onCancel: () => void
}) {
  const { source, categories } = props
  const id = useId()
  const [form, setForm] = useState<SourceForm>(() => (source ? formOf(source) : EMPTY))
  const [error, setError] = useState<string | null>(null)
  const set = <K extends keyof SourceForm>(name: K, value: SourceForm[K]) => {
    setForm((current) => ({ ...current, [name]: value }))
    test.reset()
  }
  const body = (): SourceForm => ({
    ...form,
    name: form.name.trim(),
    location: form.location.trim(),
    username: form.username?.trim() || null,
  })
  const save = useMutation({
    mutationFn: () =>
      source ? updateSource(source.id, body(), props.chatbot) : createSource(body(), props.chatbot),
    onSuccess: props.onDone,
    onError: (e) => setError(errorText(e)),
  })
  const test = useMutation({
    mutationFn: () => testSource({ ...body(), name: 'prueba', id: source?.id }, props.chatbot),
  })
  const needsCategory = form.category_mode === 'fixed' && form.category_id === null
  const valid = form.name.trim() !== '' && form.location.trim() !== '' && !needsCategory

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    if (valid && !save.isPending) save.mutate()
  }

  const field = (name: string) => `${id}-${name}`
  return (
    <form
      onSubmit={onSubmit}
      aria-label={source ? t.sources.edit(source.name) : t.sources.add}
      className="flex flex-col gap-3 rounded border border-borde p-3 text-sm"
    >
      <div className="grid gap-3 md:grid-cols-2">
        <label className="flex flex-col gap-1">
          {t.sources.fields.name}
          <input
            value={form.name}
            maxLength={100}
            onChange={(e) => set('name', e.target.value)}
            className="campo"
          />
        </label>
        <label className="flex flex-col gap-1">
          {t.sources.fields.kind}
          <select
            value={form.kind}
            onChange={(e) => set('kind', e.target.value as SourceKind)}
            className="campo"
          >
            {(['smb', 'local'] as const).map((kind) => (
              <option key={kind} value={kind}>
                {t.sources.kinds[kind]}
              </option>
            ))}
          </select>
        </label>
        <div className="flex flex-col gap-1 md:col-span-2">
          <label className="flex flex-col gap-1">
            {t.sources.fields.location}
            <input
              value={form.location}
              maxLength={1024}
              spellCheck={false}
              aria-describedby={field('location')}
              onChange={(e) => set('location', e.target.value)}
              className="campo"
            />
          </label>
          <span id={field('location')} className="text-xs text-texto-secundario">
            {form.kind === 'smb' ? t.sources.hints.smb : t.sources.hints.local}
          </span>
        </div>
        {form.kind === 'smb' && (
          <>
            <div className="flex flex-col gap-1">
              <label className="flex flex-col gap-1">
                {t.sources.fields.username}
                <input
                  value={form.username ?? ''}
                  autoComplete="off"
                  aria-describedby={field('username')}
                  onChange={(e) => set('username', e.target.value)}
                  className="campo"
                />
              </label>
              <span id={field('username')} className="text-xs text-texto-secundario">
                {t.sources.hints.username}
              </span>
            </div>
            <div className="flex flex-col gap-1">
              <label className="flex flex-col gap-1">
                {t.sources.fields.password}
                <input
                  type="password"
                  autoComplete="new-password"
                  value={form.password ?? ''}
                  disabled={form.clear_password}
                  aria-describedby={source?.password_set ? field('password') : undefined}
                  onChange={(e) => set('password', e.target.value)}
                  className="campo"
                />
              </label>
              {source?.password_set && (
                <>
                  <span id={field('password')} className="text-xs text-texto-secundario">
                    {t.sources.hints.passwordSaved}
                  </span>
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={form.clear_password === true}
                      onChange={(e) => {
                        set('clear_password', e.target.checked)
                        set('password', '')
                      }}
                    />
                    {t.sources.hints.clearPassword}
                  </label>
                </>
              )}
            </div>
          </>
        )}
        <div className="flex flex-col gap-1">
          <label className="flex flex-col gap-1">
            {t.sources.fields.categoryMode}
            <select
              value={form.category_mode}
              aria-describedby={form.category_mode === 'folders' ? field('mode') : undefined}
              onChange={(e) => set('category_mode', e.target.value as CategoryMode)}
              className="campo"
            >
              {(['folders', 'fixed', 'none'] as const).map((mode) => (
                <option key={mode} value={mode}>
                  {t.sources.modes[mode]}
                </option>
              ))}
            </select>
          </label>
          {form.category_mode === 'folders' && (
            <span id={field('mode')} className="text-xs text-texto-secundario">
              {t.sources.hints.folders}
            </span>
          )}
        </div>
        {form.category_mode !== 'none' && (
          <label className="flex flex-col gap-1">
            {form.category_mode === 'fixed'
              ? t.sources.fields.category
              : t.sources.fields.rootCategory}
            <select
              value={form.category_id === null ? NONE : String(form.category_id)}
              aria-invalid={needsCategory ? true : undefined}
              onChange={(e) =>
                set('category_id', e.target.value === NONE ? null : Number(e.target.value))
              }
              className="campo"
            >
              <option value={NONE}>{t.documents.noCategory}</option>
              {categories.map((category) => (
                <option key={category.id} value={category.id}>
                  {category.name}
                </option>
              ))}
            </select>
          </label>
        )}
        <label className="flex flex-col gap-1">
          {t.sources.fields.interval}
          <input
            type="number"
            min={1}
            max={720}
            value={form.interval_hours}
            onChange={(e) => set('interval_hours', Number(e.target.value))}
            className="campo"
          />
        </label>
        <div className="flex flex-col justify-end gap-2">
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={form.recursive}
              onChange={(e) => set('recursive', e.target.checked)}
            />
            {t.sources.fields.recursive}
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={form.use_filename}
              onChange={(e) => set('use_filename', e.target.checked)}
            />
            {t.sources.fields.useFilename}
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={form.enabled}
              onChange={(e) => set('enabled', e.target.checked)}
            />
            {t.sources.fields.enabled}
          </label>
        </div>
      </div>
      {test.isSuccess && (
        <div role="status" className={test.data.ok ? 'text-exito' : 'text-error'}>
          <p>{test.data.detail}</p>
          {test.data.files.length > 0 && (
            <ul className="ml-4 list-disc text-xs text-texto-secundario">
              {test.data.files.map((file) => (
                <li key={file}>{file}</li>
              ))}
              {test.data.total > test.data.files.length && (
                <li>{t.sources.testMore(test.data.total - test.data.files.length)}</li>
              )}
            </ul>
          )}
        </div>
      )}
      {test.isError && (
        <p role="alert" className="text-error">
          {errorText(test.error)}
        </p>
      )}
      {error && (
        <p role="alert" className="text-error">
          {error}
        </p>
      )}
      <div className="flex flex-wrap justify-end gap-2">
        <button type="button" className="btn btn-secundario" onClick={props.onCancel}>
          {t.sources.cancel}
        </button>
        <button
          type="button"
          className="btn btn-secundario"
          disabled={!form.location.trim() || test.isPending}
          onClick={() => test.mutate()}
        >
          {test.isPending ? t.sources.testing : t.sources.test}
        </button>
        <button type="submit" className="btn btn-primario" disabled={!valid || save.isPending}>
          {save.isPending ? t.sources.saving : t.sources.save}
        </button>
      </div>
    </form>
  )
}
