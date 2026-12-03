/**
 * Cliente de la API del widget (`/api/v1/widget/*`, ver backend/app/api/widget.py).
 *
 * Se usa desde otra web: nunca envía cookies (`credentials: 'omit'`); se identifica con el
 * token de `POST /widget/session` en `Authorization`.
 */
import { readSSE } from '../../src/api/sse'

export interface WidgetConfig {
  title: string
  button_label: string
  position: 'right' | 'left'
  icon_url: string | null
  app_name: string
  ai_notice: string
  welcome_message: string | null
  suggested_questions: string[]
  colors: Record<string, string>
  font_sans: string
  max_message_length: number
}

export interface Source {
  number: number
  document_id: string | null
  filename: string
  title: string | null
  url: string | null
  page: number | null
  heading: string | null
  snippet: string
  cited: boolean
  /** Enlace firmado al original, relativo al chatbot. */
  file_url?: string
}

export type ChatEvent =
  | { event: 'conversation'; data: { id: string; title: string } }
  | { event: 'scope'; data: unknown }
  | { event: 'retrieval_failed'; data: { detail: string } }
  | { event: 'token'; data: { content: string } }
  | { event: 'sources'; data: { sources: Source[] } }
  | { event: 'done'; data: { message_id: number } }
  | { event: 'error'; data: { detail: string } }

export interface Session {
  token: string
  /** Momento (ms) a partir del cual el token ya no vale. */
  expiresAt: number
}

export class WidgetApiError extends Error {
  readonly status: number
  readonly detail: string | null

  constructor(status: number, detail: string | null) {
    super(detail ?? `HTTP ${status}`)
    this.status = status
    this.detail = detail
  }
}

// Margen para no usar un token que caduca mientras se responde.
const EXPIRY_MARGIN_MS = 60_000

async function errorOf(response: Response): Promise<WidgetApiError> {
  let detail: string | null = null
  try {
    const body: unknown = await response.json()
    if (body && typeof body === 'object' && 'detail' in body && typeof body.detail === 'string') {
      detail = body.detail
    }
  } catch {
    // Sin cuerpo JSON (p. ej. un proxy).
  }
  return new WidgetApiError(response.status, detail)
}

export class WidgetClient {
  /** `base`: dirección del chatbot (de donde se cargó el script), sin barra final. */
  readonly base: string
  private readonly now: () => number
  private readonly query: string

  /** `chatbot`: identificador; sin él, el predeterminado. */
  constructor(base: string, now: () => number = Date.now, chatbot: string | null = null) {
    this.base = base
    this.now = now
    this.query = chatbot ? `?chatbot=${encodeURIComponent(chatbot)}` : ''
  }

  url(path: string): string {
    return `${this.base}${path}`
  }

  private async request(path: string, init: RequestInit = {}): Promise<Response> {
    const response = await fetch(this.url(`/api/v1/widget${path}${this.query}`), {
      ...init,
      credentials: 'omit',
    })
    if (!response.ok) throw await errorOf(response)
    return response
  }

  async config(): Promise<WidgetConfig> {
    return (await (await this.request('/config')).json()) as WidgetConfig
  }

  async newSession(): Promise<Session> {
    const data = (await (await this.request('/session', { method: 'POST' })).json()) as {
      token: string
      expires_in: number
    }
    return { token: data.token, expiresAt: this.now() + data.expires_in * 1000 }
  }

  isValid(session: Session | null): session is Session {
    return !!session && session.expiresAt - EXPIRY_MARGIN_MS > this.now()
  }

  /** Eventos de la respuesta. Un 401 (token caducado o revocado) llega como error. */
  async *chat(
    session: Session,
    message: string,
    conversationId: string | null,
    signal?: AbortSignal,
  ): AsyncGenerator<ChatEvent> {
    const response = await this.request('/chat', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'text/event-stream',
        Authorization: `Bearer ${session.token}`,
      },
      body: JSON.stringify({ message, conversation_id: conversationId }),
      signal,
    })
    if (!response.body) throw new WidgetApiError(response.status, null)
    for await (const raw of readSSE(response.body)) {
      yield { event: raw.event, data: JSON.parse(raw.data) } as ChatEvent
    }
  }

  /** Enlace al original de una fuente (los PDF, en la página citada). */
  sourceHref(source: Source): string | null {
    const page = source.page && /\.pdf$/i.test(source.filename) ? `#page=${source.page}` : ''
    // Los documentos añadidos por su dirección enlazan a la original.
    if (source.url) return `${source.url}${page}`
    if (source.file_url) return `${this.url(source.file_url)}${page}`
    return null
  }
}
