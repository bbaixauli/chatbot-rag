/**
 * Interfaz del widget (#31): un botón flotante que abre un panel de chat, todo dentro de un
 * Shadow DOM. Sin historial de conversaciones: solo la conversación en curso, que se
 * conserva al navegar por la web anfitriona (ver `storage.ts`).
 *
 * Accesibilidad: el panel es un diálogo no modal (la web sigue siendo usable con él
 * abierto, así que el foco no se atrapa); Esc lo cierra y devuelve el foco al botón. La
 * lista de mensajes es un `role="log"` con `aria-busy` mientras se genera la respuesta, para
 * que se lea completa y no palabra a palabra.
 */
import {
  type ChatEvent,
  type Session,
  type Source,
  type WidgetConfig,
  WidgetApiError,
  type WidgetClient,
} from './api'
import { externalLink, renderMarkdown } from './markdown'
import { type StateStore, type StoredMessage, type WidgetState, emptyState } from './storage'
import { styles } from './styles'
import { texts } from './texts'

const SVG_NS = 'http://www.w3.org/2000/svg'

function svgIcon(paths: string[]): SVGSVGElement {
  const svg = document.createElementNS(SVG_NS, 'svg')
  svg.setAttribute('viewBox', '0 0 24 24')
  svg.setAttribute('fill', 'none')
  svg.setAttribute('stroke', 'currentColor')
  svg.setAttribute('stroke-width', '2')
  svg.setAttribute('stroke-linecap', 'round')
  svg.setAttribute('stroke-linejoin', 'round')
  svg.setAttribute('aria-hidden', 'true')
  svg.setAttribute('focusable', 'false')
  for (const d of paths) {
    const path = document.createElementNS(SVG_NS, 'path')
    path.setAttribute('d', d)
    svg.append(path)
  }
  return svg
}

// Iconos de trazo (estilo Lucide): bocadillo, cerrar y nueva conversación.
const CHAT_ICON = ['M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z']
const CLOSE_ICON = ['M18 6 6 18', 'm6 6 12 12']
const NEW_ICON = ['M12 5v14', 'M5 12h14']

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  props: Partial<Record<string, string>> = {},
  children: (Node | string)[] = [],
): HTMLElementTagNameMap[K] {
  const element = document.createElement(tag)
  for (const [name, value] of Object.entries(props)) {
    if (value !== undefined) element.setAttribute(name, value)
  }
  element.append(...children)
  return element
}

const isSlides = (filename: string) => /\.(pptx|odp)$/i.test(filename)

/** «documento · pág. N» o «documento — sección». */
export function sourceLabel(source: Source): string {
  const name = source.title || source.filename
  if (source.page) {
    const location = isSlides(source.filename) ? texts.slide : texts.page
    const section = source.heading?.split(' > ').at(-1)
    return `${name} · ${location(source.page)}${section ? ` — ${section}` : ''}`
  }
  if (source.heading && source.heading !== name) return `${name} — ${source.heading}`
  return name
}

export function errorMessage(error: unknown): string {
  if (error instanceof WidgetApiError) {
    if (error.status === 403) return texts.unavailable
    if (error.status === 429) return texts.tooManyRequests
    if (error.status === 422 && error.detail) return error.detail
  }
  return texts.connectionError
}

export class ChatWidget {
  readonly host: HTMLElement
  private readonly root: ShadowRoot
  private readonly launcher: HTMLButtonElement
  private readonly panel: HTMLElement
  private readonly log: HTMLElement
  private readonly suggestions: HTMLElement
  private readonly textarea: HTMLTextAreaElement
  private readonly sendButton: HTMLButtonElement
  private readonly stopButton: HTMLButtonElement
  private readonly inputError: HTMLElement
  private state: WidgetState
  private abort: AbortController | null = null
  private readonly messageElements = new Map<StoredMessage, HTMLElement>()

  private readonly client: WidgetClient
  private readonly config: WidgetConfig
  private readonly store: StateStore

  constructor(client: WidgetClient, config: WidgetConfig, store: StateStore) {
    this.client = client
    this.config = config
    this.store = store
    this.state = store.load()
    this.host = el('div', { 'data-chatbot-widget': '' })
    if (config.position === 'left') this.host.classList.add('izquierda')
    for (const [name, value] of Object.entries(config.colors)) {
      this.host.style.setProperty(`--cw-${name}`, value)
    }
    this.host.style.setProperty('--cw-fuente', config.font_sans)
    this.root = this.host.attachShadow({ mode: 'open' })

    const icon = config.icon_url
      ? el('img', { src: client.url(config.icon_url), alt: '' })
      : svgIcon(CHAT_ICON)
    this.launcher = el(
      'button',
      {
        type: 'button',
        class: 'lanzador',
        'aria-label': config.button_label,
        title: config.button_label,
        'aria-controls': 'panel',
        'aria-expanded': 'false',
      },
      [icon],
    )
    this.launcher.addEventListener('click', () => this.toggle())

    const newButton = this.iconButton(texts.newConversation, NEW_ICON, () => this.newConversation())
    const closeButton = this.iconButton(texts.close, CLOSE_ICON, () => this.close())
    const header = el('div', { class: 'cabecera' }, [
      el('h2', { id: 'titulo' }, [config.title]),
      newButton,
      closeButton,
    ])

    this.log = el('div', { class: 'mensajes', role: 'log', 'aria-labelledby': 'titulo' })
    this.suggestions = el('div', {
      class: 'sugerencias',
      role: 'group',
      'aria-label': texts.suggestions,
    })
    for (const question of config.suggested_questions) {
      const button = el('button', { type: 'button' }, [question])
      button.addEventListener('click', () => {
        this.textarea.value = question
        this.resizeTextarea()
        this.textarea.focus()
      })
      this.suggestions.append(button)
    }

    this.textarea = el('textarea', {
      id: 'pregunta',
      rows: '1',
      placeholder: texts.placeholder,
      maxlength: String(config.max_message_length),
      'aria-describedby': 'error-pregunta',
    })
    this.textarea.addEventListener('input', () => {
      this.resizeTextarea()
      this.setInputError(null)
    })
    this.textarea.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
        event.preventDefault()
        void this.send(this.textarea.value)
      }
    })
    this.sendButton = el('button', { type: 'submit', class: 'boton' }, [texts.send])
    this.stopButton = el('button', { type: 'button', class: 'boton', hidden: '' }, [texts.stop])
    this.stopButton.addEventListener('click', () => this.abort?.abort())
    const form = el('form', { class: 'composer' }, [
      el('label', { for: 'pregunta', class: 'sr-only' }, [texts.messageLabel]),
      this.textarea,
      this.sendButton,
      this.stopButton,
    ])
    form.addEventListener('submit', (event) => {
      event.preventDefault()
      void this.send(this.textarea.value)
    })
    this.inputError = el('p', {
      id: 'error-pregunta',
      class: 'error-pregunta',
      role: 'alert',
      hidden: '',
    })

    const notice = config.ai_notice ? [el('p', { class: 'aviso-ia' }, [config.ai_notice])] : []
    this.panel = el(
      'section',
      { id: 'panel', class: 'panel', role: 'dialog', 'aria-labelledby': 'titulo', hidden: '' },
      [header, ...notice, this.log, this.suggestions, form, this.inputError],
    )
    this.panel.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.stopPropagation()
        this.close()
      }
    })

    this.root.append(el('style', {}, [styles]), this.panel, this.launcher)
    this.renderMessages()
    // Abierto en la página anterior: se mantiene, pero sin quitarle el foco a la web.
    if (this.state.open) this.setOpen(true, false)
  }

  private iconButton(label: string, paths: string[], onClick: () => void): HTMLButtonElement {
    const button = el(
      'button',
      { type: 'button', class: 'icono', 'aria-label': label, title: label },
      [svgIcon(paths)],
    )
    button.addEventListener('click', onClick)
    return button
  }

  get isOpen(): boolean {
    return !this.panel.hidden
  }

  open(): void {
    this.setOpen(true, true)
  }

  close(): void {
    this.setOpen(false, true)
  }

  toggle(): void {
    if (this.isOpen) this.close()
    else this.open()
  }

  private setOpen(open: boolean, moveFocus: boolean): void {
    this.panel.hidden = !open
    this.launcher.setAttribute('aria-expanded', String(open))
    this.state.open = open
    this.save()
    if (!moveFocus) return
    if (open) {
      this.scrollToEnd()
      this.textarea.focus()
    } else {
      this.launcher.focus()
    }
  }

  /** Olvida la conversación: la siguiente pregunta usa una identidad nueva. */
  newConversation(): void {
    this.abort?.abort()
    this.state = { ...emptyState(), open: this.isOpen }
    this.renderMessages()
    this.save()
    this.textarea.focus()
  }

  get busy(): boolean {
    return this.abort !== null
  }

  async send(value: string): Promise<void> {
    const text = value.trim()
    if (!text || this.busy) return
    if (text.length > this.config.max_message_length) {
      this.setInputError(texts.tooLong(this.config.max_message_length))
      return
    }
    this.textarea.value = ''
    this.resizeTextarea()
    const answer: StoredMessage = { role: 'assistant', content: '' }
    this.state.messages.push({ role: 'user', content: text }, answer)
    this.renderMessages()
    const abort = new AbortController()
    this.setBusy(abort)
    try {
      await this.ask(text, answer, abort.signal)
    } catch (error) {
      if (abort.signal.aborted) {
        answer.error = texts.stopped
      } else if (error instanceof WidgetApiError && error.status === 401) {
        // Token caducado o revocado: identidad nueva y se repite la pregunta una vez.
        this.resetSession(answer)
        try {
          await this.ask(text, answer, abort.signal)
        } catch (retryError) {
          answer.error = abort.signal.aborted ? texts.stopped : errorMessage(retryError)
        }
      } else {
        answer.error = errorMessage(error)
      }
    } finally {
      this.setBusy(null)
      this.renderMessage(answer)
      this.save()
      if (this.isOpen) this.textarea.focus()
    }
  }

  private async session(answer: StoredMessage): Promise<Session> {
    if (this.client.isValid(this.state.session)) return this.state.session
    if (this.state.session) this.resetSession(answer)
    this.state.session = await this.client.newSession()
    this.save()
    return this.state.session
  }

  /** Empieza de nuevo en el servidor (la conversación anterior ya no es accesible). */
  private resetSession(answer: StoredMessage): void {
    this.state.session = null
    this.state.conversationId = null
    answer.notice = texts.sessionExpired
  }

  private async ask(text: string, answer: StoredMessage, signal: AbortSignal): Promise<void> {
    const session = await this.session(answer)
    const events = this.client.chat(session, text, this.state.conversationId, signal)
    for await (const event of events) this.apply(event, answer)
  }

  private apply(event: ChatEvent, answer: StoredMessage): void {
    switch (event.event) {
      case 'conversation':
        this.state.conversationId = event.data.id
        this.save()
        return
      case 'retrieval_failed':
        answer.notice = event.data.detail
        break
      case 'token':
        answer.content += event.data.content
        break
      case 'sources':
        answer.sources = event.data.sources
        break
      case 'error':
        answer.error = event.data.detail
        break
      default:
        return
    }
    this.renderMessage(answer)
  }

  private setBusy(abort: AbortController | null): void {
    this.abort = abort
    const busy = abort !== null
    this.log.setAttribute('aria-busy', String(busy))
    this.sendButton.hidden = busy
    this.stopButton.hidden = !busy
    this.suggestions.hidden = busy || this.state.messages.length > 0
  }

  private setInputError(message: string | null): void {
    this.inputError.textContent = message ?? ''
    this.inputError.hidden = !message
    if (message) this.textarea.setAttribute('aria-invalid', 'true')
    else this.textarea.removeAttribute('aria-invalid')
  }

  private resizeTextarea(): void {
    this.textarea.style.height = 'auto'
    this.textarea.style.height = `${this.textarea.scrollHeight}px`
  }

  private save(): void {
    this.store.save(this.state)
  }

  private scrollToEnd(): void {
    this.log.scrollTop = this.log.scrollHeight
  }

  private renderMessages(): void {
    this.messageElements.clear()
    const welcome = this.config.welcome_message
      ? [this.assistantBubble(renderMarkdown(this.config.welcome_message))]
      : []
    this.log.replaceChildren(...welcome)
    for (const message of this.state.messages) this.renderMessage(message)
    this.suggestions.hidden =
      this.busy || this.state.messages.length > 0 || !this.config.suggested_questions.length
  }

  private assistantBubble(content: Node): HTMLElement {
    return el('div', { class: 'mensaje asistente' }, [
      el('span', { class: 'sr-only' }, [`${texts.assistant}: `]),
      el('div', { class: 'contenido' }, [content]),
    ])
  }

  private renderMessage(message: StoredMessage): void {
    let element = this.messageElements.get(message)
    if (!element) {
      element = el('div')
      this.messageElements.set(message, element)
      this.log.append(element)
    }
    const nearEnd = this.log.scrollHeight - this.log.scrollTop - this.log.clientHeight < 80
    if (message.role === 'user') {
      element.className = 'mensaje usuario'
      element.replaceChildren(
        el('span', { class: 'sr-only' }, [`${texts.you}: `]),
        document.createTextNode(message.content),
      )
    } else {
      element.replaceWith((element = this.renderAnswer(message)))
      this.messageElements.set(message, element)
    }
    if (nearEnd) this.scrollToEnd()
  }

  private renderAnswer(message: StoredMessage): HTMLElement {
    const sources = message.sources ?? []
    const byNumber = new Map(sources.map((s) => [s.number, s]))
    const cite = (n: number) => {
      const source = byNumber.get(n)
      const href = source && this.client.sourceHref(source)
      return source && href ? { href, title: sourceLabel(source) } : null
    }
    const content =
      message.content || message.error || message.notice
        ? renderMarkdown(message.content, cite)
        : el('p', { class: 'pensando' }, [texts.thinking])
    const bubble = this.assistantBubble(content)
    if (message.notice) bubble.append(el('p', { class: 'aviso', role: 'note' }, [message.notice]))
    if (sources.length) bubble.append(this.renderSources(sources))
    if (message.error) bubble.append(el('p', { class: 'error' }, [message.error]))
    return bubble
  }

  private renderSources(sources: Source[]): HTMLElement {
    const cited = sources.some((s) => s.cited)
    const list = el('ol')
    for (const source of sources) {
      const href = this.client.sourceHref(source)
      const label = sourceLabel(source)
      const item = el('li', { value: String(source.number) })
      if (href) {
        const link = externalLink(href, label)
        link.append(el('span', { class: 'sr-only' }, [` ${texts.opensInNewTab}`]))
        item.append(link)
      } else {
        item.append(label)
      }
      list.append(item)
    }
    return el('div', { class: 'fuentes' }, [
      el('p', {}, [cited ? texts.citedSources : texts.consultedSources]),
      list,
    ])
  }
}
