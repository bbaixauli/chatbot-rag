import { useMutation, useQueryClient } from '@tanstack/react-query'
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
} from '../../api/chatbots'
import { ApiError, CHATBOTS_KEY } from '../../api/client'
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
  const save = useMutation({
    mutationFn: (changes: ChatbotChanges) => updateChatbot(chatbot.slug, changes),
    onSuccess: props.onSaved,
  })

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    if (save.isPending) return
    save.mutate({
      title: values.title,
      description: values.description,
      ldap_group_dn: values.group.trim() || null,
      enabled,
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
