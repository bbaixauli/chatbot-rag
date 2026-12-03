import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { MessageSquare } from 'lucide-react'
import { type ReactNode, useEffect, useState } from 'react'
import { Link } from 'react-router'
import { getAccessConfig } from '../../api/admin'
import { forChatbot } from '../../api/chatbots'
import { ApiError } from '../../api/client'
import {
  type AdminWidget,
  type WidgetSettings,
  deleteWidgetIcon,
  getWidget,
  saveWidget,
  uploadWidgetIcon,
  widgetSnippet,
} from '../../api/widget'
import { usePageTitle } from '../../hooks/usePageTitle'
import { t } from '../../i18n/es'
import { useSelectedChatbot } from './chatbot'
import { ADMIN_SESSION_KEY } from './session'

const WIDGET_KEY = ['admin', 'widget'] as const
const ACCESS_KEY = ['admin', 'access'] as const
const TEXT_MAX_LENGTH = 80

/** Mensaje del servidor si es un error de validación (422); si no, el genérico. */
const detailOr = (error: unknown, fallback: string) =>
  error instanceof ApiError && error.status === 422 && error.detail ? error.detail : fallback

/** Administración del widget para otras webs (#31). */
export function WidgetPage() {
  usePageTitle(t.widget.title)
  const queryClient = useQueryClient()
  const [chatbot] = useSelectedChatbot()
  const widgetKey = [...WIDGET_KEY, chatbot ?? null]
  const widget = useQuery({ queryKey: widgetKey, queryFn: () => getWidget(chatbot) })
  const update = (data: AdminWidget) => queryClient.setQueryData(widgetKey, data)

  // Si la sesión ha caducado, se vuelve a comprobar y el guard redirige al login.
  const unauthorized = widget.error instanceof ApiError && widget.error.status === 401
  useEffect(() => {
    if (unauthorized) void queryClient.invalidateQueries({ queryKey: ADMIN_SESSION_KEY })
  }, [unauthorized, queryClient])

  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-6">
      <div>
        <h1 className="text-2xl font-bold">{t.widget.title}</h1>
        <p className="text-sm text-texto-secundario">{t.widget.description}</p>
      </div>
      {widget.isPending ? (
        <p className="text-texto-secundario">{t.common.loading}</p>
      ) : widget.isError ? (
        <p role="alert" className="text-error">
          {t.widget.loadError}
        </p>
      ) : (
        <>
          <Status widget={widget.data} chatbot={chatbot} />
          <SettingsForm initial={widget.data} chatbot={chatbot} onSaved={update} />
          <IconSection current={widget.data} chatbot={chatbot} onChanged={update} />
          <SnippetSection chatbot={chatbot} />
          <PreviewSection chatbot={chatbot} available={widget.data.available} />
        </>
      )}
    </div>
  )
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-3 rounded-lg border border-borde bg-fondo p-4 md:p-6">
      <h2 className="text-lg font-bold">{title}</h2>
      {children}
    </section>
  )
}

/** Si el widget funciona y, si no, por qué (con enlace al acceso anónimo si falta). */
function Status({ widget, chatbot }: { widget: AdminWidget; chatbot?: string }) {
  const access = useQuery({
    queryKey: [...ACCESS_KEY, chatbot ?? null],
    queryFn: () => getAccessConfig(chatbot),
  })
  const accessOk =
    access.data &&
    (access.data.mode === 'ldap' ? access.data.anonymous_allowed : access.data.private_sessions)
  return (
    <div className="flex flex-col gap-2">
      {widget.available ? (
        <p className="rounded border border-exito bg-exito-suave px-4 py-3 text-sm text-exito">
          {t.widget.available}
        </p>
      ) : (
        <p className="rounded border border-aviso bg-aviso-suave px-4 py-3 text-sm text-aviso">
          {t.widget.unavailable(widget.unavailable_reason ?? '')}
        </p>
      )}
      {access.data && !accessOk && (
        <p className="text-sm text-texto-secundario">
          {access.data.mode === 'ldap'
            ? t.widget.accessRequiredLdap
            : t.widget.accessRequiredPrivate}{' '}
          <Link to={forChatbot('/admin/chat', chatbot)}>{t.widget.accessLink}</Link>
        </p>
      )}
    </div>
  )
}

const toForm = (w: WidgetSettings) => ({
  enabled: w.enabled,
  origins: w.allowed_origins.join('\n'),
  title: w.title,
  button_label: w.button_label,
  position: w.position,
})

function SettingsForm(props: {
  initial: AdminWidget
  chatbot?: string
  onSaved: (data: AdminWidget) => void
}) {
  const [form, setForm] = useState(() => toForm(props.initial))
  const save = useMutation({
    mutationFn: (settings: WidgetSettings) => saveWidget(settings, props.chatbot),
    onSuccess: (data) => {
      props.onSaved(data)
      // Los orígenes vuelven normalizados (sin barra final, sin repetir…).
      setForm(toForm(data))
    },
  })
  const edit = (change: Partial<typeof form>) => {
    setForm((current) => ({ ...current, ...change }))
    save.reset()
  }

  return (
    <Section title={t.widget.settingsTitle}>
      <form
        className="flex flex-col gap-4"
        onSubmit={(e) => {
          e.preventDefault()
          if (save.isPending) return
          save.mutate({
            enabled: form.enabled,
            allowed_origins: form.origins
              .split('\n')
              .map((o) => o.trim())
              .filter(Boolean),
            title: form.title,
            button_label: form.button_label,
            position: form.position,
          })
        }}
      >
        <label className="flex items-center gap-2 text-sm font-medium">
          <input
            type="checkbox"
            checked={form.enabled}
            onChange={(e) => edit({ enabled: e.target.checked })}
            className="h-5 w-5 accent-marca"
          />
          {t.widget.enabledLabel}
        </label>
        <div className="flex flex-col gap-1">
          <label htmlFor="widget-origins" className="text-sm font-medium">
            {t.widget.originsLabel}
          </label>
          <p id="widget-origins-hint" className="text-sm text-texto-secundario">
            {t.widget.originsHint}
          </p>
          <textarea
            id="widget-origins"
            aria-describedby="widget-origins-hint"
            rows={4}
            value={form.origins}
            onChange={(e) => edit({ origins: e.target.value })}
            placeholder="https://www.organizacion.es"
            spellCheck={false}
            className="campo font-mono text-sm"
          />
        </div>
        <div className="grid gap-4 md:grid-cols-2">
          <div className="flex flex-col gap-1">
            <label htmlFor="widget-title" className="text-sm font-medium">
              {t.widget.titleLabel}
            </label>
            <input
              id="widget-title"
              type="text"
              maxLength={TEXT_MAX_LENGTH}
              value={form.title}
              onChange={(e) => edit({ title: e.target.value })}
              className="campo text-sm"
            />
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor="widget-button" className="text-sm font-medium">
              {t.widget.buttonLabel}
            </label>
            <input
              id="widget-button"
              type="text"
              aria-describedby="widget-button-hint"
              maxLength={TEXT_MAX_LENGTH}
              value={form.button_label}
              onChange={(e) => edit({ button_label: e.target.value })}
              className="campo text-sm"
            />
            <p id="widget-button-hint" className="text-xs text-texto-secundario">
              {t.widget.buttonHint}
            </p>
          </div>
        </div>
        <fieldset className="flex flex-col gap-1 text-sm">
          <legend className="mb-1 font-medium">{t.widget.positionLegend}</legend>
          {(
            [
              ['right', t.widget.positionRight],
              ['left', t.widget.positionLeft],
            ] as const
          ).map(([value, label]) => (
            <label key={value} className="flex items-center gap-2">
              <input
                type="radio"
                name="widget-position"
                value={value}
                checked={form.position === value}
                onChange={() => edit({ position: value })}
                className="h-4 w-4 accent-marca"
              />
              {label}
            </label>
          ))}
        </fieldset>
        <div className="flex flex-wrap items-center justify-end gap-4">
          {save.isSuccess && (
            <p role="status" className="text-sm text-exito">
              {t.widget.saved}
            </p>
          )}
          {save.isError && (
            <p role="alert" className="text-sm text-error">
              {detailOr(save.error, t.widget.saveError)}
            </p>
          )}
          <button type="submit" disabled={save.isPending} className="btn btn-primario">
            {save.isPending ? t.widget.saving : t.widget.save}
          </button>
        </div>
      </form>
    </Section>
  )
}

function IconSection(props: {
  current: AdminWidget
  chatbot?: string
  onChanged: (d: AdminWidget) => void
}) {
  const upload = useMutation({
    mutationFn: (file: File) => uploadWidgetIcon(file, props.chatbot),
    onSuccess: props.onChanged,
  })
  const remove = useMutation({
    mutationFn: () => deleteWidgetIcon(props.chatbot),
    onSuccess: props.onChanged,
  })
  const icon = props.current.icon_url
  return (
    <Section title={t.widget.iconTitle}>
      <p className="text-sm text-texto-secundario">{t.widget.iconHint}</p>
      <div className="flex flex-wrap items-center gap-4">
        {/* Como en el widget: sobre el color de marca. */}
        <span className="flex h-14 w-14 items-center justify-center rounded-full bg-marca p-3 text-sobre-marca">
          {icon ? (
            <img src={icon} alt={t.widget.currentIcon} className="h-full w-full object-contain" />
          ) : (
            <MessageSquare aria-hidden size={28} />
          )}
        </span>
        {icon ? (
          <button
            type="button"
            className="btn btn-secundario"
            disabled={remove.isPending}
            onClick={() => window.confirm(t.widget.confirmDeleteIcon) && remove.mutate()}
          >
            {t.widget.deleteIcon}
          </button>
        ) : (
          <p className="text-sm text-texto-secundario">{t.widget.defaultIcon}</p>
        )}
      </div>
      <label className="flex flex-col gap-1 text-sm font-medium">
        {t.widget.uploadIcon}
        <input
          type="file"
          accept=".svg,.png,.webp,image/svg+xml,image/png,image/webp"
          disabled={upload.isPending}
          onChange={(e) => {
            const file = e.target.files?.[0]
            if (file) upload.mutate(file)
            e.target.value = ''
          }}
          className="campo text-sm"
        />
      </label>
      {upload.isError && (
        <p role="alert" className="text-sm text-error">
          {detailOr(upload.error, t.widget.iconError)}
        </p>
      )}
      {(upload.isSuccess || remove.isSuccess) && (
        <p role="status" className="text-sm text-exito">
          {t.widget.iconSaved}
        </p>
      )}
    </Section>
  )
}

function SnippetSection({ chatbot }: { chatbot?: string }) {
  const snippet = widgetSnippet(window.location.origin, chatbot)
  const [copied, setCopied] = useState<boolean | null>(null)
  return (
    <Section title={t.widget.snippetTitle}>
      <p className="text-sm text-texto-secundario">{t.widget.snippetHint}</p>
      <pre className="rounded border border-borde bg-fondo-alt p-3 text-sm break-all whitespace-pre-wrap">
        <code>{snippet}</code>
      </pre>
      <div className="flex flex-wrap items-center gap-4">
        <button
          type="button"
          className="btn btn-secundario"
          onClick={() =>
            navigator.clipboard.writeText(snippet).then(
              () => setCopied(true),
              () => setCopied(false),
            )
          }
        >
          {t.widget.copy}
        </button>
        {copied !== null && (
          <p role="status" className={`text-sm ${copied ? 'text-exito' : 'text-error'}`}>
            {copied ? t.widget.copied : t.widget.copyError}
          </p>
        )}
      </div>
      <p className="text-sm text-texto-secundario">{t.widget.snippetCsp}</p>
    </Section>
  )
}

/** Monta el propio widget en esta página (el chatbot se admite como origen, #31). */
function PreviewSection({ available, chatbot }: { available: boolean; chatbot?: string }) {
  const [shown, setShown] = useState(false)
  const [error, setError] = useState(false)

  useEffect(() => {
    if (!shown) return
    let cancelled = false
    const loading = import('../../../widget/src/main')
    void loading.then(async ({ start }) => {
      const widget = await start(window.location.origin, chatbot)
      if (!widget && !cancelled) {
        setError(true)
        setShown(false)
      }
    })
    return () => {
      cancelled = true
      void loading.then(({ stop }) => stop())
    }
  }, [shown, chatbot])

  return (
    <Section title={t.widget.previewTitle}>
      <p className="text-sm text-texto-secundario">
        {available ? t.widget.previewHint : t.widget.previewUnavailable}
      </p>
      <div className="flex flex-wrap items-center gap-4">
        <button
          type="button"
          className="btn btn-secundario"
          disabled={!available && !shown}
          onClick={() => {
            setError(false)
            setShown(!shown)
          }}
        >
          {shown ? t.widget.hidePreview : t.widget.showPreview}
        </button>
        {error && (
          <p role="alert" className="text-sm text-error">
            {t.widget.previewError}
          </p>
        )}
      </div>
    </Section>
  )
}
