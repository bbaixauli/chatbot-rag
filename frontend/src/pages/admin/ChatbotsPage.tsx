import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import {
  ADMIN_CHATBOTS_KEY,
  createChatbot,
  deleteChatbot,
  forChatbot,
  updateChatbot,
  type AdminChatbot,
  type ChatbotChanges,
  type ChatbotOverrides,
} from '../../api/chatbots'
import { ApiError, CHATBOTS_KEY } from '../../api/client'
import { APP_CONFIG_KEY, getAppConfig } from '../../api/config'
import { AUTH_SESSION_KEY } from '../../auth/session'
import { usePageTitle } from '../../hooks/usePageTitle'
import { t } from '../../i18n/es'
import { useAdminChatbots } from './chatbot'
import { ADMIN_SESSION_KEY } from './session'

const SLUG_PATTERN = '[a-z0-9]+(-[a-z0-9]+)*'

/** Explicación del servidor, si la hay (identificador repetido, chatbot con documentos…). */
const message = (error: unknown) =>
  error instanceof ApiError && error.detail ? error.detail : t.chatbots.error

/** Alta, cambios y borrado de los chatbots (#130). */
export function ChatbotsPage() {
  usePageTitle(t.chatbots.title)
  const queryClient = useQueryClient()
  const chatbots = useAdminChatbots()
  const [notice, setNotice] = useState<string | null>(null)
  const [editing, setEditing] = useState<string | null>(null)

  // Si la sesión ha caducado, se vuelve a comprobar y el guard redirige al login.
  const unauthorized = chatbots.error instanceof ApiError && chatbots.error.status === 401
  useEffect(() => {
    if (unauthorized) void queryClient.invalidateQueries({ queryKey: ADMIN_SESSION_KEY })
  }, [unauthorized, queryClient])

  const changed = async (text: string) => {
    setNotice(text)
    setEditing(null)
    await queryClient.invalidateQueries({ queryKey: ADMIN_CHATBOTS_KEY })
    // Los que ofrece el chat.
    void queryClient.invalidateQueries({ queryKey: CHATBOTS_KEY })
    // El acceso anónimo y el widget dependen de si el chatbot está activado y de su grupo.
    void queryClient.invalidateQueries({ queryKey: AUTH_SESSION_KEY })
    void queryClient.invalidateQueries({ queryKey: ['admin', 'widget'] })
  }

  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold">{t.chatbots.title}</h1>
        <p className="text-sm text-texto-secundario">{t.chatbots.description}</p>
      </div>
      {notice && (
        <p role="status" className="text-sm text-exito">
          {notice}
        </p>
      )}
      {chatbots.isPending ? (
        <p className="text-texto-secundario">{t.common.loading}</p>
      ) : chatbots.isError ? (
        <p role="alert" className="text-error">
          {t.chatbots.loadError}
        </p>
      ) : (
        <ul aria-label={t.chatbots.title} className="flex flex-col gap-4">
          {chatbots.data.map((chatbot) => (
            <li
              key={chatbot.slug}
              className="flex flex-col gap-3 rounded-lg border border-borde bg-fondo p-4"
            >
              {editing === chatbot.slug ? (
                <EditForm
                  chatbot={chatbot}
                  onCancel={() => setEditing(null)}
                  onSaved={() => changed(t.chatbots.saved)}
                />
              ) : (
                <ChatbotCard
                  chatbot={chatbot}
                  onEdit={() => {
                    setNotice(null)
                    setEditing(chatbot.slug)
                  }}
                  onRemoved={() => changed(t.chatbots.removed)}
                />
              )}
            </li>
          ))}
        </ul>
      )}
      <CreateForm onCreated={(chatbot) => changed(t.chatbots.created(chatbot.title))} />
    </div>
  )
}

function Badge({ children, tone }: { children: string; tone: 'info' | 'aviso' }) {
  const style =
    tone === 'info'
      ? 'border-info bg-info-suave text-info'
      : 'border-aviso bg-aviso-suave text-aviso'
  return (
    <span className={`rounded border px-2 py-0.5 text-xs font-semibold ${style}`}>{children}</span>
  )
}

function ChatbotCard(props: {
  chatbot: AdminChatbot
  onEdit: () => void
  onRemoved: () => Promise<unknown>
}) {
  const { chatbot } = props
  const remove = useMutation({
    mutationFn: () => deleteChatbot(chatbot.slug),
    onSuccess: props.onRemoved,
  })
  const empty = chatbot.documents === 0 && chatbot.conversations === 0
  // El predeterminado es el que se administra sin indicar ninguno.
  const slug = chatbot.is_default ? undefined : chatbot.slug
  const sections = [
    ['/admin/prompt', t.nav.prompt],
    ['/admin/documents', t.nav.documents],
    ['/admin/chat', t.nav.chatStart],
    ['/admin/widget', t.nav.widget],
  ] as const
  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-lg font-bold">{chatbot.title}</h2>
        <code className="text-sm text-texto-secundario">{chatbot.slug}</code>
        {chatbot.is_default && <Badge tone="info">{t.chatbots.defaultBadge}</Badge>}
        {chatbot.anonymous_allowed && <Badge tone="info">{t.chatbots.anonymousBadge}</Badge>}
        {!chatbot.enabled && <Badge tone="aviso">{t.chatbots.disabledBadge}</Badge>}
        {Object.keys(chatbot.overrides ?? {}).length > 0 && (
          <Badge tone="info">{t.chatbots.overridesBadge}</Badge>
        )}
      </div>
      {chatbot.description && <p className="text-sm">{chatbot.description}</p>}
      <p className="text-sm text-texto-secundario">
        {t.chatbots.usage(chatbot.documents, chatbot.conversations)}
      </p>
      {chatbot.ldap_group_dn && (
        <p className="text-sm break-all text-texto-secundario">{chatbot.ldap_group_dn}</p>
      )}
      <nav aria-label={t.chatbots.sections(chatbot.title)} className="flex flex-wrap gap-4 text-sm">
        {sections.map(([to, label]) => (
          <Link key={to} to={forChatbot(to, slug)}>
            {label}
          </Link>
        ))}
      </nav>
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          aria-label={t.chatbots.editing(chatbot.title)}
          onClick={props.onEdit}
          className="btn btn-secundario"
        >
          {t.chatbots.edit}
        </button>
        {!chatbot.is_default && (
          <button
            type="button"
            aria-label={`${t.chatbots.remove} ${chatbot.title}`}
            disabled={!empty || remove.isPending}
            onClick={() => {
              if (window.confirm(t.chatbots.confirmRemove(chatbot.title))) remove.mutate()
            }}
            className="btn btn-secundario"
          >
            {t.chatbots.remove}
          </button>
        )}
        {!chatbot.is_default && !empty && (
          <span className="text-xs text-texto-secundario">{t.chatbots.removeHint}</span>
        )}
      </div>
      {remove.isError && (
        <p role="alert" className="text-sm text-error">
          {message(remove.error)}
        </p>
      )}
    </>
  )
}

interface Values {
  title: string
  description: string
  group: string
}

/** Campos comunes del alta y la edición. */
function Fields({ values, onChange }: { values: Values; onChange: (v: Partial<Values>) => void }) {
  const id = useId()
  return (
    <>
      <label className="flex flex-col gap-1 text-sm font-medium">
        {t.chatbots.titleLabel}
        <input
          value={values.title}
          onChange={(e) => onChange({ title: e.target.value })}
          maxLength={100}
          required
          className="campo"
        />
      </label>
      <label className="flex flex-col gap-1 text-sm font-medium">
        {t.chatbots.descriptionLabel}
        <textarea
          value={values.description}
          onChange={(e) => onChange({ description: e.target.value })}
          maxLength={1000}
          rows={2}
          className="campo text-sm"
        />
      </label>
      <div className="flex flex-col gap-1">
        <label htmlFor={`${id}-group`} className="text-sm font-medium">
          {t.chatbots.group}
        </label>
        <input
          id={`${id}-group`}
          aria-describedby={`${id}-group-hint`}
          value={values.group}
          onChange={(e) => onChange({ group: e.target.value })}
          maxLength={1000}
          spellCheck={false}
          placeholder="cn=grupo,ou=groups,dc=ejemplo,dc=org"
          className="campo font-mono text-sm"
        />
        <p id={`${id}-group-hint`} className="text-xs text-texto-secundario">
          {t.chatbots.groupHint}
        </p>
      </div>
    </>
  )
}

/** Ajustes que se pueden tener propios (#163), con sus rangos (los del servidor). */
const NUMBER_OVERRIDES = [
  { name: 'top_k', group: 'rag', min: 1, max: 50, step: 1 },
  { name: 'min_score', group: 'rag', min: 0, max: 1, step: 0.01 },
  { name: 'neighbor_chunks', group: 'rag', min: 0, max: 3, step: 1 },
  { name: 'full_document_max_chars', group: 'rag', min: 0, max: undefined, step: 1 },
  { name: 'temperature', group: 'llm', min: 0, max: 2, step: 0.1 },
] as const
const BOOLEAN_OVERRIDES = ['detect_document_names', 'detect_category_names'] as const

type OverrideName = (typeof NUMBER_OVERRIDES)[number]['name'] | (typeof BOOLEAN_OVERRIDES)[number]
/** Valores del formulario: texto en los números, '' / 'true' / 'false' en los demás. */
type OverrideValues = Record<OverrideName, string>

function overrideValues(overrides: ChatbotOverrides): OverrideValues {
  const values = {} as OverrideValues
  for (const { name } of NUMBER_OVERRIDES) values[name] = String(overrides[name] ?? '')
  for (const name of BOOLEAN_OVERRIDES) values[name] = String(overrides[name] ?? '')
  return values
}

/** Los ajustes propios indicados, o el primero que no es válido. */
function toOverrides(values: OverrideValues): ChatbotOverrides | { invalid: OverrideName } {
  const overrides: Record<string, number | boolean> = {}
  for (const { name, min, max, step } of NUMBER_OVERRIDES) {
    const text = values[name].trim().replace(',', '.')
    if (!text) continue
    const number = Number(text)
    const integer = step === 1
    if (
      !Number.isFinite(number) ||
      number < min ||
      (max !== undefined && number > max) ||
      (integer && !Number.isInteger(number))
    ) {
      return { invalid: name }
    }
    overrides[name] = number
  }
  for (const name of BOOLEAN_OVERRIDES) {
    if (values[name]) overrides[name] = values[name] === 'true'
  }
  return overrides
}

const overrideLabel = (name: OverrideName) =>
  name === 'temperature'
    ? t.config.groups.llm.fields.temperature
    : (t.config.groups.rag.fields as Record<string, string>)[name]

/** Ajustes propios del chatbot (#163): vacíos, los de la configuración global. */
function OverrideFields(props: { values: OverrideValues; onChange: (v: OverrideValues) => void }) {
  const id = useId()
  const config = useQuery({ queryKey: APP_CONFIG_KEY, queryFn: getAppConfig })
  const globalValue = (group: 'rag' | 'llm', name: string) =>
    config.data?.groups[group]?.values[name]
  const set = (name: OverrideName, value: string) =>
    props.onChange({ ...props.values, [name]: value })
  return (
    <fieldset className="flex flex-col gap-3 rounded border border-borde p-3">
      <legend className="px-1 text-sm font-medium">{t.chatbots.overrides.legend}</legend>
      <p id={`${id}-hint`} className="text-xs text-texto-secundario">
        {t.chatbots.overrides.hint}
      </p>
      <div className="grid gap-3 md:grid-cols-2">
        {NUMBER_OVERRIDES.map(({ name, group, min, max, step }) => {
          const current = globalValue(group, name)
          return (
            <label key={name} className="flex flex-col gap-1 text-sm">
              {overrideLabel(name)}
              <input
                type="number"
                inputMode="decimal"
                min={min}
                max={max}
                step={step}
                value={props.values[name]}
                placeholder={
                  current === undefined ? '' : t.chatbots.overrides.globalValue(String(current))
                }
                aria-describedby={`${id}-hint`}
                onChange={(e) => set(name, e.target.value)}
                className="campo text-sm"
              />
            </label>
          )
        })}
        {BOOLEAN_OVERRIDES.map((name) => {
          const current = globalValue('rag', name)
          return (
            <label key={name} className="flex flex-col gap-1 text-sm">
              {overrideLabel(name)}
              <select
                value={props.values[name]}
                onChange={(e) => set(name, e.target.value)}
                className="campo text-sm"
              >
                <option value="">
                  {t.chatbots.overrides.inherit(
                    current === true
                      ? t.chatbots.overrides.yes
                      : current === false
                        ? t.chatbots.overrides.no
                        : '—',
                  )}
                </option>
                <option value="true">{t.chatbots.overrides.yes}</option>
                <option value="false">{t.chatbots.overrides.no}</option>
              </select>
            </label>
          )
        })}
      </div>
    </fieldset>
  )
}

function EditForm(props: {
  chatbot: AdminChatbot
  onCancel: () => void
  onSaved: () => Promise<unknown>
}) {
  const { chatbot } = props
  const [values, setValues] = useState<Values>({
    title: chatbot.title,
    description: chatbot.description,
    group: chatbot.ldap_group_dn ?? '',
  })
  const [enabled, setEnabled] = useState(chatbot.enabled)
  const [overrides, setOverrides] = useState(() => overrideValues(chatbot.overrides ?? {}))
  const [invalid, setInvalid] = useState<OverrideName | null>(null)
  const save = useMutation({
    mutationFn: (changes: ChatbotChanges) => updateChatbot(chatbot.slug, changes),
    onSuccess: props.onSaved,
  })

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    if (save.isPending) return
    const own = toOverrides(overrides)
    if ('invalid' in own) {
      setInvalid(own.invalid)
      return
    }
    setInvalid(null)
    save.mutate({
      title: values.title,
      description: values.description,
      ldap_group_dn: values.group.trim() || null,
      enabled,
      overrides: own,
    })
  }

  return (
    <form
      onSubmit={onSubmit}
      aria-label={t.chatbots.editing(chatbot.title)}
      className="flex flex-col gap-3"
    >
      <Fields values={values} onChange={(v) => setValues((current) => ({ ...current, ...v }))} />
      <label className="flex items-center gap-2 text-sm font-medium">
        <input
          type="checkbox"
          checked={enabled}
          onChange={(e) => setEnabled(e.target.checked)}
          className="h-5 w-5 accent-marca"
        />
        {t.chatbots.enabled}
      </label>
      <OverrideFields values={overrides} onChange={setOverrides} />
      {invalid && (
        <p role="alert" className="text-sm text-error">
          {t.chatbots.overrides.invalid(overrideLabel(invalid))}
        </p>
      )}
      {save.isError && (
        <p role="alert" className="text-sm text-error">
          {message(save.error)}
        </p>
      )}
      <div className="flex flex-wrap justify-end gap-2">
        <button type="button" onClick={props.onCancel} className="btn btn-secundario">
          {t.chatbots.cancel}
        </button>
        <button type="submit" disabled={save.isPending} className="btn btn-primario">
          {save.isPending ? t.chatbots.saving : t.chatbots.save}
        </button>
      </div>
    </form>
  )
}

const EMPTY: Values = { title: '', description: '', group: '' }

function CreateForm({ onCreated }: { onCreated: (chatbot: AdminChatbot) => Promise<unknown> }) {
  const id = useId()
  const [slug, setSlug] = useState('')
  const [values, setValues] = useState<Values>(EMPTY)
  const create = useMutation({
    mutationFn: createChatbot,
    onSuccess: async (chatbot) => {
      setSlug('')
      setValues(EMPTY)
      await onCreated(chatbot)
    },
  })

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    if (create.isPending) return
    create.mutate({
      slug: slug.trim(),
      title: values.title,
      description: values.description,
      ldap_group_dn: values.group.trim() || null,
    })
  }

  return (
    <form
      onSubmit={onSubmit}
      aria-labelledby={`${id}-title`}
      className="flex flex-col gap-3 rounded-lg border border-borde bg-fondo p-4"
    >
      <h2 id={`${id}-title`} className="text-lg font-bold">
        {t.chatbots.createTitle}
      </h2>
      <div className="flex flex-col gap-1">
        <label htmlFor={`${id}-slug`} className="text-sm font-medium">
          {t.chatbots.slug}
        </label>
        <input
          id={`${id}-slug`}
          aria-describedby={`${id}-slug-hint`}
          value={slug}
          onChange={(e) => setSlug(e.target.value)}
          pattern={SLUG_PATTERN}
          maxLength={50}
          required
          spellCheck={false}
          autoCapitalize="none"
          className="campo font-mono text-sm"
        />
        <p id={`${id}-slug-hint`} className="text-xs text-texto-secundario">
          {t.chatbots.slugHint}
        </p>
      </div>
      <Fields values={values} onChange={(v) => setValues((current) => ({ ...current, ...v }))} />
      {create.isError && (
        <p role="alert" className="text-sm text-error">
          {message(create.error)}
        </p>
      )}
      <div className="flex justify-end">
        <button type="submit" disabled={create.isPending} className="btn btn-primario">
          {t.chatbots.create}
        </button>
      </div>
    </form>
  )
}
