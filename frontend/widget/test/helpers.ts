/** Utilidades de los tests del widget (sin depender de la SPA). */
import { vi } from 'vitest'
import type { WidgetConfig } from '../src/api'

export const BASE = 'https://chat.example.org'

export const config = (overrides: Partial<WidgetConfig> = {}): WidgetConfig => ({
  title: 'Asistente de RR. HH.',
  button_label: 'Abrir el chat',
  position: 'right',
  icon_url: null,
  app_name: 'Chatbot',
  ai_notice: '',
  welcome_message: null,
  suggested_questions: [],
  colors: { marca: '#2563eb', 'sobre-marca': '#ffffff' },
  font_sans: 'Arial, sans-serif',
  max_message_length: 2000,
  ...overrides,
})

export const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  })

export function sse(events: Array<[string, unknown]>) {
  const text = events.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join('')
  return new Response(text, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
}

type Handler = (init: RequestInit | undefined) => Response | Promise<Response>

/** Simula `fetch` con manejadores por «MÉTODO /ruta» (sin el prefijo /api/v1/widget). */
export function mockFetch(routes: Record<string, Handler | Handler[]>) {
  const calls: Array<{ key: string; init: RequestInit | undefined }> = []
  const spy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = typeof input === 'string' ? input : (input as Request).url
    const key = `${init?.method ?? 'GET'} ${url.replace(`${BASE}/api/v1/widget`, '')}`
    calls.push({ key, init })
    const route = routes[key]
    const handler = Array.isArray(route) ? route.shift() : route
    if (!handler) return json({ detail: `sin mock: ${key}` }, 500)
    return handler(init)
  })
  return { spy, calls }
}
