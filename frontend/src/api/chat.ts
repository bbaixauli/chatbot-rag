import { API_BASE, ApiError, type Scope, type SearchScope, type Source } from './client'
import { readSSE } from './sse'

export type ChatEvent =
  | { event: 'conversation'; data: { id: string; title: string; user_message_id: number } }
  | { event: 'scope'; data: Scope }
  | { event: 'retrieval_failed'; data: { detail: string } }
  | { event: 'token'; data: { content: string } }
  | { event: 'sources'; data: { sources: Source[] } }
  | { event: 'done'; data: { message_id: number } }
  | { event: 'error'; data: { detail: string } }

/**
 * Envía un mensaje y devuelve los eventos de la respuesta en streaming. Con `scope` se limita
 * la búsqueda a esos documentos y categorías (y se guarda en la conversación); sin indicarlo,
 * se mantiene la limitación que ya tenga la conversación. `chatbot` es el de la conversación.
 */
export async function* streamChat(
  message: string,
  conversationId: string | null,
  signal?: AbortSignal,
  scope?: SearchScope,
  chatbot?: string,
): AsyncGenerator<ChatEvent> {
  const body: Record<string, unknown> = { message, conversation_id: conversationId }
  if (chatbot) body.chatbot = chatbot
  if (scope) {
    body.document_ids = scope.documentIds
    body.category_ids = scope.categoryIds
  }
  const response = await fetch(`${API_BASE}/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify(body),
    signal,
  })
  if (!response.ok || !response.body) {
    throw new ApiError(response.status, `POST /chat → ${response.status}`)
  }
  for await (const raw of readSSE(response.body)) {
    yield { event: raw.event, data: JSON.parse(raw.data) } as ChatEvent
  }
}
