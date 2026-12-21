import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  useEffect,
  useId,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
} from 'react'
import { Link, Navigate, useParams } from 'react-router'
import { ApiError } from '../../api/client'
import {
  APP_CONFIG_KEY,
  checkConnection,
  getAppConfig,
  getConfigModels,
  saveConfigGroup,
  type AppConfig,
  type ConfigChanges,
  type ConfigGroup,
  type ConfigGroupName,
  type ConfigSaveResult,
  type ModelGroupName,
  type SecretState,
} from '../../api/config'
import { changeLocalPassword } from '../../api/admin'
import { reindexAll } from '../../api/documents'
import { usePageTitle } from '../../hooks/usePageTitle'
import { t } from '../../i18n/es'
import { AUTH_SESSION_KEY } from '../../auth/session'
import { ConfigHistory } from './ConfigHistory'
import { configHistoryKey } from './configValues'
import { ConfigTransfer } from './ConfigTransfer'
import { ModelField, type ModelList } from './ModelField'
import { ADMIN_SESSION_KEY, useAdminSession } from './session'

type FieldKind =
  'text' | 'url' | 'number' | 'boolean' | 'provider' | 'select' | 'secret' | 'textarea' | 'model'

interface FieldSpec {
  name: string
  kind: FieldKind
  min?: number
  max?: number
  step?: number
  integer?: boolean
  /** Texto que puede quedar vacío (se envía `null`). */
  optional?: boolean
  /** Solo se muestra con ciertos valores del formulario (p. ej. según el proveedor). */
  visible?: (state: FormState) => boolean
  /** Opciones de un campo `select` (los textos están en `t.config.options`). */
  options?: string[]
}

interface GroupSpec {
  name: ConfigGroupName
  fields: FieldSpec[]
  testable?: boolean
  /** La prueba de conexión admite además comprobar un usuario (directorio LDAP). */
  testUser?: boolean
  /** Prueba propia (#162): `email`, un correo de prueba; `url`, descargar una dirección. */
  testKind?: 'email' | 'url'
}

const remoteProvider = (state: FormState) => state.values.provider === 'openai'
const ldapMode = (state: FormState) => state.values.auth_mode === 'ldap'
const withWindow = (state: FormState) =>
  !['', '0'].includes(String(state.values.context_window_tokens ?? '').trim())
const dailyAudit = (state: FormState) => state.values.schedule === 'daily'
const auditWithModel = (state: FormState) => state.values.use_llm === true
const auditEmail = (state: FormState) => state.values.notify_enabled === true
const stripRepeatedLines = (state: FormState) => state.values.strip_repeated_lines === true
const contextPrefix = (state: FormState) => state.values.context_prefix === true
const webRefresh = (state: FormState) => state.values.refresh_enabled === true
const ocrEnabled = (state: FormState) => state.values.enabled === true
const manualProxy = (state: FormState) => state.values.proxy_mode === 'manual'

// Rangos: los mismos que valida el servidor (backend/app/core/runtime_config.py).
const GROUPS: GroupSpec[] = [
  {
    name: 'general',
    fields: [
      { name: 'timezone', kind: 'text' },
      { name: 'log_level', kind: 'select', options: ['DEBUG', 'INFO', 'WARNING', 'ERROR'] },
    ],
  },
  {
    name: 'llm',
    testable: true,
    fields: [
      { name: 'provider', kind: 'provider' },
      { name: 'base_url', kind: 'url', visible: remoteProvider },
      { name: 'api_key', kind: 'secret', visible: remoteProvider },
      { name: 'model', kind: 'model' },
      { name: 'temperature', kind: 'number', min: 0, max: 2, step: 0.1 },
      { name: 'timeout_seconds', kind: 'number', min: 1, step: 1 },
      { name: 'max_retries', kind: 'number', min: 0, integer: true },
      { name: 'context_window_tokens', kind: 'number', min: 0, integer: true },
      {
        name: 'response_reserve_tokens',
        kind: 'number',
        min: 0,
        integer: true,
        visible: withWindow,
      },
      {
        name: 'chars_per_token',
        kind: 'number',
        min: 0,
        max: 8,
        step: 0.1,
        visible: withWindow,
      },
      {
        name: 'token_counter',
        kind: 'select',
        options: ['estimate', 'vllm'],
        visible: (state) => remoteProvider(state) && withWindow(state),
      },
      {
        name: 'tokenizer_url',
        kind: 'url',
        optional: true,
        visible: (state) =>
          remoteProvider(state) && withWindow(state) && state.values.token_counter === 'vllm',
      },
    ],
  },
  {
    name: 'embeddings',
    testable: true,
    fields: [
      { name: 'provider', kind: 'provider' },
      { name: 'base_url', kind: 'url', optional: true, visible: remoteProvider },
      { name: 'api_key', kind: 'secret', visible: remoteProvider },
      { name: 'model', kind: 'model' },
      { name: 'batch_size', kind: 'number', min: 1, integer: true },
    ],
  },
  {
    name: 'indexing',
    fields: [
      { name: 'upload_max_mb', kind: 'number', min: 1, integer: true },
      { name: 'chunk_size_chars', kind: 'number', min: 200, integer: true },
      { name: 'chunk_overlap_chars', kind: 'number', min: 0, integer: true },
      { name: 'strip_repeated_lines', kind: 'boolean' },
      {
        name: 'repeated_line_min_ratio',
        kind: 'number',
        min: 0.05,
        max: 1,
        step: 0.05,
        visible: stripRepeatedLines,
      },
      { name: 'clean_toc_leaders', kind: 'boolean' },
      { name: 'context_prefix', kind: 'boolean' },
      { name: 'pdf_headings', kind: 'boolean' },
      { name: 'document_summary', kind: 'boolean', visible: contextPrefix },
      {
        name: 'summary_llm_model',
        kind: 'model',
        optional: true,
        visible: (state) => contextPrefix(state) && state.values.document_summary === true,
      },
    ],
  },
  {
    name: 'ocr',
    testable: true,
    fields: [
      { name: 'enabled', kind: 'boolean' },
      { name: 'model', kind: 'model', optional: true, visible: ocrEnabled },
      { name: 'base_url', kind: 'url', optional: true, visible: ocrEnabled },
      { name: 'api_key', kind: 'secret', visible: ocrEnabled },
      { name: 'min_chars', kind: 'number', min: 0, max: 5000, integer: true, visible: ocrEnabled },
      { name: 'max_pages', kind: 'number', min: 1, max: 2000, integer: true, visible: ocrEnabled },
      { name: 'dpi', kind: 'number', min: 72, max: 300, integer: true, visible: ocrEnabled },
    ],
  },
  {
    name: 'rag',
    fields: [
      { name: 'enabled', kind: 'boolean' },
      { name: 'top_k', kind: 'number', min: 1, max: 50, integer: true },
      { name: 'min_score', kind: 'number', min: 0, max: 1, step: 0.01 },
      { name: 'max_context_chars', kind: 'number', min: 500, integer: true },
      { name: 'neighbor_chunks', kind: 'number', min: 0, max: 3, integer: true },
      { name: 'full_document_max_chars', kind: 'number', min: 0, integer: true },
      { name: 'condense_question', kind: 'boolean' },
      { name: 'condense_history_messages', kind: 'number', min: 1, integer: true },
      { name: 'toc_score_factor', kind: 'number', min: 0, max: 1, step: 0.05 },
      { name: 'detect_document_names', kind: 'boolean' },
      { name: 'detect_category_names', kind: 'boolean' },
      { name: 'locate_sections', kind: 'boolean' },
      { name: 'scoped_min_score', kind: 'number', min: 0, max: 1, step: 0.01 },
      { name: 'on_retrieval_failure', kind: 'select', options: ['answer', 'refuse'] },
      { name: 'no_sources_note', kind: 'boolean' },
    ],
  },
  {
    name: 'chat',
    fields: [
      { name: 'history_max_messages', kind: 'number', min: 0, integer: true },
      { name: 'max_message_length', kind: 'number', min: 1, integer: true },
      { name: 'welcome_max_length', kind: 'number', min: 1, integer: true },
      { name: 'suggested_question_max_length', kind: 'number', min: 1, integer: true },
      { name: 'system_prompt_max_length', kind: 'number', min: 1, integer: true },
    ],
  },
  {
    name: 'limits',
    fields: [
      { name: 'chat_per_minute', kind: 'number', min: 0, integer: true },
      { name: 'login_per_minute', kind: 'number', min: 0, integer: true },
    ],
  },
  {
    name: 'users',
    testable: true,
    testUser: true,
    fields: [
      { name: 'auth_mode', kind: 'select', options: ['none', 'ldap'] },
      { name: 'session_max_age_seconds', kind: 'number', min: 60, max: 2592000, integer: true },
      { name: 'ldap_url', kind: 'url', visible: ldapMode },
      { name: 'ldap_start_tls', kind: 'boolean', visible: ldapMode },
      { name: 'ldap_ca_cert', kind: 'textarea', optional: true, visible: ldapMode },
      { name: 'ldap_timeout_seconds', kind: 'number', min: 1, step: 1, visible: ldapMode },
      { name: 'ldap_bind_dn', kind: 'text', optional: true, visible: ldapMode },
      { name: 'ldap_bind_password', kind: 'secret', visible: ldapMode },
      { name: 'ldap_user_base_dn', kind: 'text', visible: ldapMode },
      { name: 'ldap_user_filter', kind: 'text', visible: ldapMode },
      { name: 'ldap_user_id_attribute', kind: 'text', visible: ldapMode },
      { name: 'ldap_display_name_attribute', kind: 'text', visible: ldapMode },
      { name: 'ldap_admin_group_dn', kind: 'text', optional: true, visible: ldapMode },
      { name: 'ldap_auditor_group_dn', kind: 'text', optional: true, visible: ldapMode },
      { name: 'ldap_nested_groups', kind: 'boolean', visible: ldapMode },
    ],
  },
  {
    name: 'audit',
    testable: true,
    testKind: 'email',
    fields: [
      { name: 'enabled', kind: 'boolean' },
      { name: 'schedule', kind: 'select', options: ['hourly', 'daily'] },
      { name: 'daily_time', kind: 'text', visible: dailyAudit },
      { name: 'max_per_run', kind: 'number', min: 1, max: 10000, integer: true },
      { name: 'use_llm', kind: 'boolean' },
      { name: 'llm_model', kind: 'model', optional: true, visible: auditWithModel },
      { name: 'llm_history_days', kind: 'number', min: 0, integer: true, visible: auditWithModel },
      { name: 'retention_days', kind: 'number', min: 0, integer: true },
      { name: 'retrieval_failure_threshold', kind: 'number', min: 0, integer: true },
      { name: 'notify_enabled', kind: 'boolean' },
      {
        name: 'notify_min_severity',
        kind: 'select',
        options: ['low', 'medium', 'high'],
        visible: auditEmail,
      },
      { name: 'notify_to', kind: 'text', optional: true, visible: auditEmail },
      { name: 'smtp_host', kind: 'text', optional: true, visible: auditEmail },
      { name: 'smtp_port', kind: 'number', min: 1, max: 65535, integer: true, visible: auditEmail },
      {
        name: 'smtp_security',
        kind: 'select',
        options: ['starttls', 'ssl', 'plain'],
        visible: auditEmail,
      },
      { name: 'smtp_username', kind: 'text', optional: true, visible: auditEmail },
      { name: 'smtp_password', kind: 'secret', visible: auditEmail },
      { name: 'smtp_from', kind: 'text', optional: true, visible: auditEmail },
    ],
  },
  {
    name: 'web',
    testable: true,
    testKind: 'url',
    fields: [
      { name: 'timeout_seconds', kind: 'number', min: 1, max: 300, integer: true },
      { name: 'allowed_domains', kind: 'text', optional: true },
      { name: 'refresh_enabled', kind: 'boolean' },
      {
        name: 'refresh_interval_hours',
        kind: 'number',
        min: 1,
        max: 720,
        integer: true,
        visible: webRefresh,
      },
      {
        name: 'not_found_limit',
        kind: 'number',
        min: 1,
        max: 100,
        integer: true,
        visible: webRefresh,
      },
    ],
  },
  {
    name: 'tls',
    testable: true,
    testKind: 'url',
    fields: [
      { name: 'ca_certs', kind: 'textarea', optional: true },
      { name: 'strict_x509', kind: 'boolean' },
      // Proxy de salida (#161).
      { name: 'proxy_mode', kind: 'select', options: ['environment', 'manual', 'none'] },
      { name: 'proxy_url', kind: 'url', optional: true, visible: manualProxy },
      { name: 'proxy_username', kind: 'text', optional: true, visible: manualProxy },
      { name: 'proxy_password', kind: 'secret', visible: manualProxy },
      { name: 'no_proxy', kind: 'text', optional: true, visible: manualProxy },
    ],
  },
]

interface FormState {
  /** Texto de los campos (números incluidos) o casillas; los secretos empiezan vacíos. */
  values: Record<string, string | boolean>
  /** Secretos marcados para quitarlos. */
  clear: Record<string, boolean>
}

const isSecret = (value: unknown): value is SecretState =>
  typeof value === 'object' && value !== null && 'configured' in value

function initialState(group: ConfigGroup): FormState {
  const values: Record<string, string | boolean> = {}
  for (const [name, value] of Object.entries(group.values)) {
    if (isSecret(value)) values[name] = ''
    else if (typeof value === 'boolean') values[name] = value
    else values[name] = value === null ? '' : String(value)
  }
  return { values, clear: {} }
}

/** Errores de validación por campo (solo de los visibles). */
function validate(spec: GroupSpec, state: FormState): Record<string, string> {
  const errors: Record<string, string> = {}
  for (const field of spec.fields) {
    if (field.visible && !field.visible(state)) continue
    const raw = state.values[field.name]
    if (typeof raw !== 'string' || field.kind === 'secret') continue
    const text = raw.trim()
    if (!text) {
      if (!field.optional) errors[field.name] = t.config.required
      continue
    }
    if (field.kind !== 'number') continue
    const number = Number(text)
    if (Number.isNaN(number)) errors[field.name] = t.config.required
    else if (field.integer && !Number.isInteger(number)) errors[field.name] = t.config.integer
    else if (
      (field.min !== undefined && number < field.min) ||
      (field.max !== undefined && number > field.max)
    ) {
      errors[field.name] = t.config.range(field.min, field.max)
    }
  }
  return errors
}

/** Cambios para la API: los campos visibles y los secretos escritos o quitados. */
function toChanges(spec: GroupSpec, state: FormState): ConfigChanges {
  const changes: ConfigChanges = {}
  const clear: string[] = []
  for (const field of spec.fields) {
    if (field.visible && !field.visible(state)) continue
    const raw = state.values[field.name]
    if (field.kind === 'secret') {
      if (state.clear[field.name]) clear.push(field.name)
      else if (typeof raw === 'string' && raw) changes[field.name] = raw
    } else if (typeof raw === 'boolean') {
      changes[field.name] = raw
    } else if (field.kind === 'number') {
      changes[field.name] = Number(raw.trim())
    } else {
      changes[field.name] = raw.trim() || (field.optional ? null : '')
    }
  }
  if (clear.length) changes.clear_secrets = clear
  return changes
}

function isDirty(spec: GroupSpec, group: ConfigGroup, state: FormState): boolean {
  const changes = toChanges(spec, state)
  return Object.entries(changes).some(([name, value]) => {
    if (name === 'clear_secrets') return true
    const current = group.values[name]
    if (isSecret(current)) return true // se ha escrito un secreto nuevo
    return value !== current
  })
}

const errorText = (error: unknown, fallback: string) =>
  error instanceof ApiError && error.detail ? error.detail : fallback

/** Apartados de la configuración (#160): cada uno con su URL (`/admin/config/<apartado>`). */
const SECTIONS = [
  { slug: 'ia', groups: ['llm', 'embeddings', 'ocr'] },
  { slug: 'documentos', groups: ['indexing', 'web'] },
  { slug: 'busqueda', groups: ['rag', 'chat'] },
  { slug: 'acceso', groups: ['users', 'limits', 'tls'] },
  { slug: 'auditoria', groups: ['audit'] },
  { slug: 'general', groups: ['general'] },
] as const satisfies readonly { slug: string; groups: readonly ConfigGroupName[] }[]

type SectionSlug = (typeof SECTIONS)[number]['slug']

/** Configuración de la aplicación (#42), por apartados (#160); un formulario por grupo. */
export function ConfigPage() {
  const { section: requested } = useParams()
  const section = SECTIONS.find((s) => s.slug === (requested ?? SECTIONS[0].slug))
  usePageTitle(section ? `${t.config.sections[section.slug]} · ${t.config.title}` : t.config.title)
  const queryClient = useQueryClient()
  const config = useQuery({ queryKey: APP_CONFIG_KEY, queryFn: getAppConfig })
  const session = useAdminSession()
  // Grupos del apartado con cambios sin guardar: se avisa antes de dejarlos (se perderían).
  const dirtyGroups = useRef(new Set<ConfigGroupName>())
  // Tras importar, los formularios vuelven a partir de lo guardado.
  const [imports, setImports] = useState(0)

  // Si la sesión ha caducado, se vuelve a comprobar y el guard redirige al login.
  const unauthorized = config.error instanceof ApiError && config.error.status === 401
  useEffect(() => {
    if (unauthorized) void queryClient.invalidateQueries({ queryKey: ADMIN_SESSION_KEY })
  }, [unauthorized, queryClient])

  useEffect(() => {
    // Recargar o cerrar la pestaña con cambios sin guardar: aviso del navegador.
    const warn = (event: BeforeUnloadEvent) => {
      if (dirtyGroups.current.size) event.preventDefault()
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [])

  if (!section) return <Navigate to="/admin/config" replace />

  function onDirtyChange(name: ConfigGroupName, dirty: boolean) {
    if (dirty) dirtyGroups.current.add(name)
    else dirtyGroups.current.delete(name)
  }

  function leaveSection(event: MouseEvent, target: SectionSlug) {
    const pending = [...dirtyGroups.current]
    if (target === section?.slug || !pending.length) return
    const names = pending.map((name) => `«${t.config.groups[name].title}»`).join(', ')
    if (window.confirm(t.config.unsavedChanges(names))) dirtyGroups.current.clear()
    else event.preventDefault()
  }

  function onSaved(result: ConfigSaveResult) {
    queryClient.setQueryData<AppConfig>(APP_CONFIG_KEY, (old) =>
      old ? { ...old, groups: { ...old.groups, [result.group]: result.config } } : old,
    )
    // Documentos desactualizados respecto al nuevo modelo o troceado.
    void queryClient.invalidateQueries({ queryKey: ['admin', 'documents-stats'] })
    if (result.group === 'users') {
      // Cambia cómo se accede al chat y qué ajustes de acceso se ofrecen.
      void queryClient.invalidateQueries({ queryKey: AUTH_SESSION_KEY })
      void queryClient.invalidateQueries({ queryKey: ['admin', 'access'] })
    }
  }

  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold">{t.config.title}</h1>
        <p className="text-sm text-texto-secundario">{t.config.description}</p>
      </div>
      <nav aria-label={t.config.sectionsLabel}>
        <ul className="pestanas">
          {SECTIONS.map(({ slug }) => (
            <li key={slug}>
              <Link
                to={`/admin/config/${slug}`}
                aria-current={slug === section.slug ? 'page' : undefined}
                onClick={(event) => leaveSection(event, slug)}
                className="pestana"
              >
                {t.config.sections[slug]}
              </Link>
            </li>
          ))}
        </ul>
      </nav>
      {config.isPending ? (
        <p className="text-texto-secundario">{t.common.loading}</p>
      ) : config.isError ? (
        <p role="alert" className="text-error">
          {t.config.loadError}
        </p>
      ) : (
        GROUPS.filter((spec) =>
          (section.groups as readonly ConfigGroupName[]).includes(spec.name),
        ).map((spec) => (
          <GroupForm
            key={`${spec.name}-${imports}`}
            spec={spec}
            group={config.data.groups[spec.name]}
            providers={
              spec.name === 'llm' || spec.name === 'embeddings'
                ? config.data.providers[spec.name]
                : []
            }
            onSaved={onSaved}
            onDirtyChange={onDirtyChange}
          />
        ))
      )}
      {section.slug === 'acceso' && session.data?.is_local && <LocalPasswordForm />}
      {section.slug === 'general' && config.isSuccess && (
        <ConfigTransfer onImported={() => setImports((n) => n + 1)} />
      )}
    </div>
  )
}

/** Contraseña de la cuenta local de administración (#164): solo la ve esa cuenta. */
function LocalPasswordForm() {
  const texts = t.config.localPassword
  const id = useId()
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [repeat, setRepeat] = useState('')
  const [mismatch, setMismatch] = useState(false)
  const change = useMutation({
    mutationFn: () => changeLocalPassword(current, next),
    onSuccess: () => {
      setCurrent('')
      setNext('')
      setRepeat('')
    },
  })

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    if (change.isPending) return
    if (next !== repeat) {
      setMismatch(true)
      return
    }
    setMismatch(false)
    change.mutate()
  }

  const field = (label: string, value: string, set: (v: string) => void, autoComplete: string) => (
    <label className="flex flex-col gap-1 text-sm font-medium">
      {label}
      <input
        type="password"
        required
        value={value}
        autoComplete={autoComplete}
        aria-describedby={autoComplete === 'new-password' ? `${id}-hint` : undefined}
        onChange={(e) => {
          set(e.target.value)
          change.reset()
        }}
        className="campo"
      />
    </label>
  )

  return (
    <section
      aria-labelledby={`${id}-title`}
      className="flex flex-col gap-4 rounded-lg border border-borde bg-fondo p-4 md:p-6"
    >
      <div>
        <h2 id={`${id}-title`} className="text-lg font-bold">
          {texts.title}
        </h2>
        <p className="text-sm text-texto-secundario">{texts.description}</p>
      </div>
      <form onSubmit={onSubmit} className="flex flex-col gap-3">
        {field(texts.current, current, setCurrent, 'current-password')}
        <div className="grid gap-3 md:grid-cols-2">
          {field(texts.new, next, setNext, 'new-password')}
          {field(texts.repeat, repeat, setRepeat, 'new-password')}
        </div>
        <p id={`${id}-hint`} className="text-xs text-texto-secundario">
          {texts.hint}
        </p>
        <div aria-live="polite">
          {change.isSuccess && <p className="text-sm text-exito">{texts.saved}</p>}
        </div>
        {(mismatch || change.isError) && (
          <p role="alert" className="text-sm text-error">
            {mismatch ? texts.mismatch : errorText(change.error, texts.error)}
          </p>
        )}
        <button type="submit" disabled={change.isPending} className="btn btn-primario self-end">
          {change.isPending ? texts.saving : texts.save}
        </button>
      </form>
    </section>
  )
}

function GroupForm(props: {
  spec: GroupSpec
  group: ConfigGroup
  providers: string[]
  onSaved: (result: ConfigSaveResult) => void
  onDirtyChange?: (name: ConfigGroupName, dirty: boolean) => void
}) {
  const { spec, group, onDirtyChange } = props
  const texts = t.config.groups[spec.name]
  const headingId = useId()
  const [state, setState] = useState(() => initialState(group))
  const [showErrors, setShowErrors] = useState(false)
  const [result, setResult] = useState<ConfigSaveResult | null>(null)
  const [testUser, setTestUser] = useState({ username: '', password: '' })
  const [testUrl, setTestUrl] = useState('')
  const [showHistory, setShowHistory] = useState(false)
  const testUrlId = useId()
  // Textos de «Probar una dirección»: los de Conexiones salientes (#161) o los de Documentos web.
  const urlTexts = spec.name === 'tls' ? t.config.testConnection : t.config.testUrl
  const queryClient = useQueryClient()

  /** El formulario vuelve a partir de lo guardado (los secretos, vacíos). */
  function applySaved(data: ConfigSaveResult) {
    setState(initialState(data.config))
    setShowErrors(false)
    setResult(data)
    test.reset()
    props.onSaved(data)
  }

  const save = useMutation({
    mutationFn: (changes: ConfigChanges) => saveConfigGroup(spec.name, changes),
    onSuccess: (data) => {
      applySaved(data)
      void queryClient.invalidateQueries({ queryKey: configHistoryKey(spec.name) })
    },
  })
  const test = useMutation({
    mutationFn: (changes: ConfigChanges) =>
      checkConnection(
        spec.name as 'llm' | 'embeddings' | 'ocr' | 'users' | 'audit' | 'web',
        changes,
      ),
  })
  const reindex = useMutation({
    mutationFn: reindexAll,
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['admin'] }),
  })

  // Modelos del servidor para el campo de modelo: se piden al mostrarse el campo, con los
  // valores del formulario (URL y clave sin guardar) y se vuelven a pedir con «Actualizar».
  const modelField = spec.fields.find((field) => field.kind === 'model')
  const modelShown = modelField !== undefined && (!modelField.visible || modelField.visible(state))
  const modelQuery = useQuery({
    queryKey: ['config-models', spec.name],
    queryFn: () => getConfigModels(spec.name as ModelGroupName, toChanges(spec, state)),
    enabled: modelShown,
    staleTime: Infinity,
    retry: false,
  })
  const models: ModelList = {
    names: modelQuery.data?.models ?? [],
    detail: modelQuery.data?.detail ?? null,
    failed: modelQuery.isError,
    loading: modelQuery.isFetching,
    refresh: () => void modelQuery.refetch(),
  }

  const errors = validate(spec, state)
  const valid = Object.keys(errors).length === 0
  const dirty = isDirty(spec, group, state)
  useEffect(() => {
    onDirtyChange?.(spec.name, dirty)
    return () => onDirtyChange?.(spec.name, false)
  }, [onDirtyChange, spec.name, dirty])

  function edit(change: (state: FormState) => FormState) {
    setState(change)
    setResult(null)
    save.reset()
    test.reset()
  }

  function submitIfValid(action: (changes: ConfigChanges) => void) {
    setShowErrors(true)
    if (valid) action(toChanges(spec, state))
  }

  /** Prueba de conexión con los valores del formulario, sin guardarlos. */
  function runTest() {
    if (test.isPending || (spec.testKind === 'url' && !testUrl.trim())) return
    submitIfValid((changes) => {
      if (spec.testKind === 'url') test.mutate({ ...changes, test_url: testUrl.trim() })
      else if (spec.testUser && testUser.username.trim()) {
        test.mutate({
          ...changes,
          test_username: testUser.username.trim(),
          test_password: testUser.password,
        })
      } else test.mutate(changes)
    })
  }

  /** Intro en un campo de prueba prueba, en vez de enviar el formulario: guardarlo vaciaría
   * los secretos recién escritos y guardaría lo que solo se quería probar. */
  function testOnEnter(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key !== 'Enter') return
    event.preventDefault()
    runTest()
  }

  return (
    <section
      aria-labelledby={headingId}
      className="flex flex-col gap-4 rounded-lg border border-borde bg-fondo p-4 md:p-6"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 id={headingId} className="text-lg font-bold">
            {texts.title}
          </h2>
          <p className="text-sm text-texto-secundario">{texts.description}</p>
          <p className="text-xs text-texto-secundario">
            {group.updated_by === 'env' || !group.updated_at
              ? t.config.fromEnv
              : t.config.updated(group.updated_by, group.updated_at)}
          </p>
        </div>
        <button
          type="button"
          className="btn btn-secundario text-sm"
          aria-expanded={showHistory}
          onClick={() => setShowHistory((shown) => !shown)}
        >
          {showHistory ? t.config.history.hide : t.config.history.show}
        </button>
      </div>
      {showHistory && <ConfigHistory group={spec.name} dirty={dirty} onRestored={applySaved} />}
      <form
        noValidate
        aria-labelledby={headingId}
        className="flex flex-col gap-4"
        onSubmit={(e) => {
          e.preventDefault()
          if (!save.isPending && dirty) submitIfValid((changes) => save.mutate(changes))
        }}
      >
        <div className="grid gap-4 md:grid-cols-2">
          {spec.fields
            .filter((field) => !field.visible || field.visible(state))
            .map((field) => (
              <Field
                key={field.name}
                group={spec.name}
                field={field}
                state={state}
                secret={group.values[field.name]}
                providers={props.providers}
                models={models}
                reindex={group.reindex_fields.includes(field.name)}
                error={showErrors ? errors[field.name] : undefined}
                onChange={edit}
              />
            ))}
        </div>

        {spec.testUser && state.values.auth_mode === 'ldap' && (
          <fieldset className="flex flex-col gap-2 rounded border border-borde p-3">
            <legend className="px-1 text-sm font-medium">{t.config.testUser.legend}</legend>
            <p className="text-xs text-texto-secundario">{t.config.testUser.hint}</p>
            <div className="grid gap-3 md:grid-cols-2">
              <label className="flex flex-col gap-1 text-sm">
                {t.config.testUser.username}
                <input
                  type="text"
                  autoComplete="off"
                  value={testUser.username}
                  onChange={(e) => setTestUser((u) => ({ ...u, username: e.target.value }))}
                  onKeyDown={testOnEnter}
                  className="campo text-sm"
                />
              </label>
              <label className="flex flex-col gap-1 text-sm">
                {t.config.testUser.password}
                <input
                  type="password"
                  autoComplete="off"
                  value={testUser.password}
                  onChange={(e) => setTestUser((u) => ({ ...u, password: e.target.value }))}
                  onKeyDown={testOnEnter}
                  className="campo text-sm"
                />
              </label>
            </div>
          </fieldset>
        )}

        {spec.testKind === 'url' && (
          <fieldset className="flex flex-col gap-2 rounded border border-borde p-3">
            <legend className="px-1 text-sm font-medium">{urlTexts.legend}</legend>
            <p id={`${testUrlId}-hint`} className="text-xs text-texto-secundario">
              {urlTexts.hint}
            </p>
            <div className="flex flex-wrap items-end gap-2">
              <label className="flex grow flex-col gap-1 text-sm">
                {urlTexts.label}
                <input
                  type="url"
                  value={testUrl}
                  placeholder="https://"
                  aria-describedby={`${testUrlId}-hint`}
                  onChange={(e) => {
                    setTestUrl(e.target.value)
                    test.reset()
                  }}
                  onKeyDown={testOnEnter}
                  className="campo text-sm"
                />
              </label>
              <button
                type="button"
                className="btn btn-secundario"
                disabled={test.isPending || !testUrl.trim()}
                onClick={runTest}
              >
                {test.isPending ? t.config.testing : urlTexts.button}
              </button>
            </div>
          </fieldset>
        )}

        {showErrors && !valid && (
          <p role="alert" className="text-sm text-error">
            {t.config.invalid}
          </p>
        )}
        {save.isError && (
          <p role="alert" className="text-sm text-error">
            {errorText(save.error, t.config.saveError)}
          </p>
        )}
        {result && (
          <div role="status" className="flex flex-col gap-2 text-sm">
            <p className="text-exito">{t.config.saved}</p>
            {result.warnings.map((warning) => (
              <p key={warning} className="text-aviso">
                {warning}
              </p>
            ))}
          </div>
        )}
        {result?.requires_reindex && result.warnings.length > 0 && (
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              className="btn btn-secundario"
              disabled={reindex.isPending || reindex.isSuccess}
              onClick={() => reindex.mutate()}
            >
              {reindex.isPending ? t.config.reindexing : t.config.reindexNow}
            </button>
            {reindex.isSuccess && (
              <p role="status" className="text-sm text-exito">
                {t.config.reindexStarted(reindex.data.scheduled)}
              </p>
            )}
            {reindex.isError && (
              <p role="alert" className="text-sm text-error">
                {t.config.reindexError}
              </p>
            )}
          </div>
        )}
        {test.isSuccess && (
          <p role="status" className={`text-sm ${test.data.ok ? 'text-exito' : 'text-error'}`}>
            {test.data.detail}
          </p>
        )}
        {test.isError && (
          <p role="alert" className="text-sm text-error">
            {errorText(test.error, t.config.testError)}
          </p>
        )}

        <div className="flex flex-wrap items-center justify-end gap-3">
          {spec.testable && spec.testKind !== 'url' && (
            <button
              title={spec.testKind === 'email' ? t.config.testEmailHint : undefined}
              type="button"
              className="btn btn-secundario"
              disabled={test.isPending}
              onClick={runTest}
            >
              {test.isPending
                ? t.config.testing
                : spec.testKind === 'email'
                  ? t.config.testEmail
                  : t.config.test}
            </button>
          )}
          <button type="submit" className="btn btn-primario" disabled={save.isPending || !dirty}>
            {save.isPending ? t.config.saving : t.config.save}
          </button>
        </div>
      </form>
    </section>
  )
}

function Field(props: {
  group: ConfigGroupName
  field: FieldSpec
  state: FormState
  secret: unknown
  providers: string[]
  models: ModelList
  reindex: boolean
  error?: string
  onChange: (change: (state: FormState) => FormState) => void
}) {
  const { field, state, error } = props
  const texts = t.config.groups[props.group]
  const label = (texts.fields as Record<string, string>)[field.name] ?? field.name
  const hint = (texts.hints as Record<string, string | undefined>)[field.name]
  const id = `config-${props.group}-${field.name}`
  const hintId = `${id}-ayuda`
  const errorId = `${id}-error`
  const value = state.values[field.name]
  const setValue = (next: string | boolean) =>
    props.onChange((s) => ({ ...s, values: { ...s.values, [field.name]: next } }))

  const notes: ReactNode[] = []
  if (hint) notes.push(hint)
  if (props.reindex) notes.push(t.config.reindexNote)
  const describedBy = [notes.length ? hintId : '', error ? errorId : ''].filter(Boolean).join(' ')
  const description = (
    <>
      {notes.length > 0 && (
        <span id={hintId} className="text-xs text-texto-secundario">
          {notes.map((note, i) => (
            <span key={i}>
              {i > 0 ? ' ' : ''}
              {note}
            </span>
          ))}
        </span>
      )}
      {error && (
        <span id={errorId} className="text-xs text-error">
          {error}
        </span>
      )}
    </>
  )

  if (field.kind === 'boolean') {
    return (
      <div className="flex flex-col gap-1 md:col-span-2">
        <label className="flex items-center gap-2 text-sm font-medium">
          <input
            id={id}
            type="checkbox"
            checked={value === true}
            aria-describedby={describedBy || undefined}
            onChange={(e) => setValue(e.target.checked)}
            className="h-5 w-5 accent-marca"
          />
          {label}
        </label>
        {description}
      </div>
    )
  }

  if (field.kind === 'select') {
    const current = typeof value === 'string' ? value : ''
    return (
      <div className="flex flex-col gap-1 md:col-span-2">
        <label htmlFor={id} className="text-sm font-medium">
          {label}
        </label>
        <select
          id={id}
          value={current}
          aria-describedby={describedBy || undefined}
          onChange={(e) => setValue(e.target.value)}
          className="campo text-sm"
        >
          {(field.options ?? []).map((option) => (
            <option key={option} value={option}>
              {(texts as { options?: Record<string, string> }).options?.[option] ??
                t.config.options[option] ??
                option}
            </option>
          ))}
        </select>
        {description}
      </div>
    )
  }

  if (field.kind === 'textarea') {
    return (
      <div className="flex flex-col gap-1 md:col-span-2">
        <label htmlFor={id} className="text-sm font-medium">
          {label}
        </label>
        <textarea
          id={id}
          rows={4}
          spellCheck={false}
          value={typeof value === 'string' ? value : ''}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy || undefined}
          onChange={(e) => setValue(e.target.value)}
          className="campo font-mono text-xs"
        />
        {description}
      </div>
    )
  }

  if (field.kind === 'provider') {
    const current = typeof value === 'string' ? value : ''
    // El valor guardado se conserva aunque ya no se ofrezca (p. ej. el simulado en producción).
    const options = props.providers.includes(current)
      ? props.providers
      : [current, ...props.providers]
    return (
      <div className="flex flex-col gap-1 md:col-span-2">
        <label htmlFor={id} className="text-sm font-medium">
          {label}
        </label>
        <select
          id={id}
          value={current}
          aria-describedby={describedBy || undefined}
          onChange={(e) => setValue(e.target.value)}
          className="campo text-sm"
        >
          {options.map((option) => (
            <option key={option} value={option}>
              {t.config.providers[option] ?? option}
            </option>
          ))}
        </select>
        {description}
      </div>
    )
  }

  if (field.kind === 'model') {
    return (
      <ModelField
        id={id}
        label={label}
        value={typeof value === 'string' ? value : ''}
        optional={field.optional === true}
        models={props.models}
        invalid={error !== undefined}
        describedBy={describedBy}
        description={description}
        onChange={setValue}
      />
    )
  }

  if (field.kind === 'secret') {
    const secret = isSecret(props.secret) ? props.secret : { configured: false, unreadable: false }
    const status = secret.unreadable
      ? t.config.secret.unreadable
      : secret.configured
        ? t.config.secret.configured
        : t.config.secret.empty
    const statusId = `${id}-estado`
    const cleared = state.clear[field.name] === true
    return (
      <div className="flex flex-col gap-1 md:col-span-2">
        <label htmlFor={id} className="text-sm font-medium">
          {label}
        </label>
        <input
          id={id}
          type="password"
          autoComplete="off"
          value={typeof value === 'string' ? value : ''}
          disabled={cleared}
          aria-describedby={[statusId, describedBy].filter(Boolean).join(' ')}
          onChange={(e) => setValue(e.target.value)}
          className="campo text-sm"
        />
        <span
          id={statusId}
          className={`text-xs ${secret.unreadable ? 'text-aviso' : 'text-texto-secundario'}`}
        >
          {status}
        </span>
        {description}
        {secret.configured && (
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={cleared}
              onChange={(e) => {
                const checked = e.target.checked
                props.onChange((s) => ({
                  values: { ...s.values, [field.name]: '' },
                  clear: { ...s.clear, [field.name]: checked },
                }))
              }}
              className="h-5 w-5 accent-marca"
            />
            {t.config.secret.clear}
          </label>
        )}
      </div>
    )
  }

  const wide = field.kind === 'url' || field.kind === 'text'
  return (
    <div className={`flex flex-col gap-1 ${wide ? 'md:col-span-2' : ''}`}>
      <label htmlFor={id} className="text-sm font-medium">
        {label}
      </label>
      <input
        id={id}
        type={field.kind === 'number' ? 'number' : field.kind === 'url' ? 'url' : 'text'}
        inputMode={field.kind === 'number' ? (field.integer ? 'numeric' : 'decimal') : undefined}
        min={field.min}
        max={field.max}
        step={field.integer ? 1 : (field.step ?? 'any')}
        value={typeof value === 'string' ? value : ''}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy || undefined}
        onChange={(e) => setValue(e.target.value)}
        className="campo text-sm"
      />
      {description}
    </div>
  )
}
