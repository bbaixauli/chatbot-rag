/**
 * Estado del widget en `sessionStorage` de la web anfitriona: la conversación sigue al
 * navegar por sus páginas y se pierde al cerrar la pestaña (#31).
 *
 * El almacenamiento puede no estar disponible (navegación privada, bloqueado por la web):
 * entonces el widget funciona igual, pero sin conservar nada.
 */
import type { Session, Source } from './api'

export interface StoredMessage {
  role: 'user' | 'assistant'
  content: string
  sources?: Source[]
  /** Aviso (p. ej. que no se pudo consultar la documentación). */
  notice?: string
  /** La respuesta falló o se detuvo. */
  error?: string
}

export interface WidgetState {
  session: Session | null
  conversationId: string | null
  messages: StoredMessage[]
  open: boolean
}

// Se conservan las últimas: suficientes para releer, sin llenar el almacenamiento.
const MAX_STORED_MESSAGES = 60

export const emptyState = (): WidgetState => ({
  session: null,
  conversationId: null,
  messages: [],
  open: false,
})

function storage(): Storage | null {
  try {
    return window.sessionStorage
  } catch {
    return null
  }
}

export class StateStore {
  private readonly key: string

  /** Un estado por chatbot (una web podría incluir dos). */
  constructor(base: string, chatbot: string | null = null) {
    this.key = `chatbot-widget:${base}${chatbot ? `#${chatbot}` : ''}`
  }

  load(): WidgetState {
    try {
      const raw = storage()?.getItem(this.key)
      if (!raw) return emptyState()
      const data = JSON.parse(raw) as Partial<WidgetState>
      return {
        session: data.session ?? null,
        conversationId: data.conversationId ?? null,
        messages: Array.isArray(data.messages) ? data.messages : [],
        open: data.open === true,
      }
    } catch {
      return emptyState()
    }
  }

  save(state: WidgetState): void {
    try {
      const messages = state.messages.slice(-MAX_STORED_MESSAGES)
      storage()?.setItem(this.key, JSON.stringify({ ...state, messages }))
    } catch {
      // Lleno o bloqueado: no se conserva.
    }
  }
}
