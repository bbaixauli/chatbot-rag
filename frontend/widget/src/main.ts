/**
 * Punto de entrada del widget (#31). La web anfitriona solo incluye:
 *
 *   <script src="https://chatbot.organizacion.es/widget/chatbot.js" async></script>
 *
 * Con varios chatbots (#130), `data-chatbot="identificador"` indica cuál; sin él, el
 * predeterminado.
 *
 * La dirección del chatbot se toma del propio script. Si el widget no está disponible para
 * esta web (desactivado, sin acceso anónimo u origen no permitido), no se muestra nada.
 */
import { WidgetClient } from './api'
import { StateStore } from './storage'
import { ChatWidget } from './widget'

const SCRIPT_PATH = /\/widget\/chatbot\.js$/

declare global {
  interface Window {
    __chatbotWidget?: ChatWidget | 'cargando'
  }
}

/** Dirección del chatbot a partir de la del script (admite que esté en un subdirectorio). */
export function chatbotBase(scriptSrc: string): string | null {
  try {
    const url = new URL(scriptSrc)
    if (!SCRIPT_PATH.test(url.pathname)) return null
    return `${url.origin}${url.pathname.replace(SCRIPT_PATH, '')}`
  } catch {
    return null
  }
}

/** Carga la configuración y muestra el widget. Devuelve `null` si no está disponible. */
export async function start(
  base: string,
  chatbot: string | null = null,
): Promise<ChatWidget | null> {
  if (window.__chatbotWidget) return null // ya incluido en la página
  window.__chatbotWidget = 'cargando'
  const client = new WidgetClient(base, Date.now, chatbot)
  let widget: ChatWidget
  try {
    widget = new ChatWidget(client, await client.config(), new StateStore(base, chatbot))
  } catch (error) {
    delete window.__chatbotWidget
    console.info('Chatbot: el widget no está disponible en esta web.', error)
    return null
  }
  // Quitado (`stop`) mientras se cargaba la configuración: no se muestra.
  if (window.__chatbotWidget !== 'cargando') return null
  document.body.append(widget.host)
  window.__chatbotWidget = widget
  return widget
}

/** Quita el widget de la página (vista previa de la administración). */
export function stop(): void {
  const current = window.__chatbotWidget
  if (current instanceof ChatWidget) current.host.remove()
  delete window.__chatbotWidget
}

function script(): HTMLScriptElement | null {
  const current = document.currentScript
  if (current instanceof HTMLScriptElement && current.src) return current
  const found = [...document.querySelectorAll<HTMLScriptElement>('script[src]')].find((s) =>
    SCRIPT_PATH.test(new URL(s.src, location.href).pathname),
  )
  return found ?? null
}

// `document.currentScript` solo existe mientras se ejecuta el script: se lee ahora.
const element = script()
const base = element && chatbotBase(element.src)
const chatbot = element?.dataset.chatbot?.trim() || null
if (base) {
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => void start(base, chatbot), { once: true })
  } else {
    void start(base, chatbot)
  }
}
