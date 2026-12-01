import { within } from '@testing-library/dom'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'
import { BASE, config, json, mockFetch, sse } from '../test/helpers'
import { WidgetApiError, type WidgetConfig, WidgetClient } from './api'
import { StateStore, emptyState } from './storage'
import { ChatWidget, errorMessage, sourceLabel } from './widget'

const SESSION = () => json({ token: 'tok', expires_in: 3600 })
const SOURCE = {
  number: 1,
  document_id: 'd1',
  filename: 'guia.pdf',
  title: 'Guía de vacaciones',
  url: null,
  page: 2,
  heading: null,
  snippet: '',
  cited: true,
  file_url: '/api/v1/widget/documents/d1/file?t=firma',
}

afterEach(() => {
  document.body.replaceChildren()
  sessionStorage.clear()
})

function mount(overrides: Partial<WidgetConfig> = {}) {
  const widget = new ChatWidget(new WidgetClient(BASE), config(overrides), new StateStore(BASE))
  document.body.append(widget.host)
  const shadow = widget.host.shadowRoot!
  return { widget, shadow, ui: within(shadow as unknown as HTMLElement) }
}

describe('ChatWidget', () => {
  it('muestra un botón accesible que abre y cierra el panel', async () => {
    const user = userEvent.setup()
    const { shadow, ui } = mount()
    const launcher = ui.getByRole('button', { name: 'Abrir el chat' })
    expect(launcher).toHaveAttribute('aria-expanded', 'false')
    expect(ui.queryByRole('dialog')).toBeNull()

    await user.click(launcher)
    const dialog = ui.getByRole('dialog', { name: 'Asistente de RR. HH.' })
    expect(launcher).toHaveAttribute('aria-expanded', 'true')
    expect(shadow.activeElement).toBe(ui.getByRole('textbox', { name: 'Escribe tu pregunta' }))

    await user.keyboard('{Escape}')
    expect(dialog).not.toBeVisible()
    expect(shadow.activeElement).toBe(launcher)

    await user.click(launcher)
    await user.click(ui.getByRole('button', { name: 'Cerrar el chat' }))
    expect(ui.queryByRole('dialog')).toBeNull()
  })

  it('aplica icono, posición, colores y aviso de IA', () => {
    const { widget, ui } = mount({
      icon_url: '/api/v1/widget/icon?v=1',
      position: 'left',
      ai_notice: 'Respuestas generadas por IA.',
    })
    expect(widget.host).toHaveClass('izquierda')
    expect(widget.host.style.getPropertyValue('--cw-marca')).toBe('#2563eb')
    expect(widget.host.style.getPropertyValue('--cw-fuente')).toBe('Arial, sans-serif')
    const launcher = ui.getByRole('button', { name: 'Abrir el chat' })
    expect(launcher.querySelector('img')).toHaveAttribute('src', `${BASE}/api/v1/widget/icon?v=1`)
    widget.open()
    expect(ui.getByText('Respuestas generadas por IA.')).toBeInTheDocument()
  })

  it('el mensaje inicial y las preguntas sugeridas preparan la pregunta', async () => {
    const user = userEvent.setup()
    const { widget, ui } = mount({
      welcome_message: '¡Hola! Pregúntame por **vacaciones**.',
      suggested_questions: ['¿Cuántos días tengo?'],
    })
    widget.open()
    expect(ui.getByText('vacaciones').tagName).toBe('STRONG')
    await user.click(ui.getByRole('button', { name: '¿Cuántos días tengo?' }))
    expect(ui.getByRole('textbox')).toHaveValue('¿Cuántos días tengo?')
  })

  it('envía la pregunta y muestra la respuesta con sus fuentes', async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch({
      'POST /session': SESSION,
      'POST /chat': [
        () =>
          sse([
            ['conversation', { id: 'c1', title: 'x' }],
            ['token', { content: 'Tienes 23 días ' }],
            ['token', { content: '[1].' }],
            ['sources', { sources: [SOURCE] }],
            ['done', { message_id: 1 }],
          ]),
        () =>
          sse([
            ['conversation', { id: 'c1', title: 'x' }],
            ['token', { content: 'Sí.' }],
          ]),
      ],
    })
    const { widget, ui } = mount({ suggested_questions: ['¿Cuántos días tengo?'] })
    widget.open()

    await user.type(ui.getByRole('textbox'), '¿Cuántos días tengo?{Enter}')

    const log = ui.getByRole('log')
    expect(await within(log).findByText(/Tienes 23 días/)).toBeInTheDocument()
    expect(log).toHaveAttribute('aria-busy', 'false')
    expect(ui.queryByRole('group', { name: 'Preguntas sugeridas' })).toBeNull()
    const href = `${BASE}/api/v1/widget/documents/d1/file?t=firma#page=2`
    expect(within(log).getByRole('link', { name: '[1]' })).toHaveAttribute('href', href)
    const sourceLink = within(log).getByRole('link', { name: /Guía de vacaciones · pág. 2/ })
    expect(sourceLink).toHaveAttribute('href', href)
    expect(sourceLink).toHaveAttribute('target', '_blank')
    expect(within(log).getByText('Fuentes citadas')).toBeInTheDocument()

    // La siguiente pregunta sigue la conversación con el mismo token.
    await user.type(ui.getByRole('textbox'), 'Y más{Enter}')
    expect(await within(log).findByText('Sí.')).toBeInTheDocument()
    expect(calls.filter((c) => c.key === 'POST /session')).toHaveLength(1)
    expect(JSON.parse(calls.at(-1)!.init!.body as string).conversation_id).toBe('c1')
    expect(new StateStore(BASE).load()).toMatchObject({
      conversationId: 'c1',
      session: { token: 'tok' },
    })
  })

  it('con el token caducado o revocado, empieza de nuevo y repite la pregunta', async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch({
      'POST /session': [SESSION, () => json({ token: 'nuevo', expires_in: 3600 })],
      'POST /chat': [
        () => json({ detail: 'Sesión caducada' }, 401),
        () => sse([['token', { content: 'Respuesta' }]]),
      ],
    })
    const { widget, ui } = mount()
    widget.open()
    await user.type(ui.getByRole('textbox'), 'Hola{Enter}')

    expect(await ui.findByText('Respuesta')).toBeInTheDocument()
    expect(ui.getByRole('note')).toHaveTextContent('La sesión había caducado')
    const auth = calls
      .filter((c) => c.key === 'POST /chat')
      .map((c) => (c.init!.headers as Record<string, string>).Authorization)
    expect(auth).toEqual(['Bearer tok', 'Bearer nuevo'])
  })

  it('muestra los avisos y errores de la respuesta', async () => {
    const user = userEvent.setup()
    mockFetch({
      'POST /session': SESSION,
      'POST /chat': [
        () =>
          sse([
            ['retrieval_failed', { detail: 'No se pudo consultar la documentación.' }],
            ['token', { content: 'Parcial' }],
            ['error', { detail: 'El modelo no responde.' }],
          ]),
        () => json({ detail: 'x' }, 403),
      ],
    })
    const { widget, ui } = mount()
    widget.open()
    await user.type(ui.getByRole('textbox'), 'Hola{Enter}')
    expect(await ui.findByText('El modelo no responde.')).toBeInTheDocument()
    expect(ui.getByText('No se pudo consultar la documentación.')).toBeInTheDocument()

    await user.type(ui.getByRole('textbox'), 'Otra{Enter}')
    expect(await ui.findByText('El chat no está disponible en este momento.')).toBeInTheDocument()
  })

  it('se puede detener la respuesta', async () => {
    const user = userEvent.setup()
    mockFetch({
      'POST /session': SESSION,
      'POST /chat': (init) =>
        new Promise<Response>((_, reject) => {
          init!.signal!.addEventListener('abort', () =>
            reject(new DOMException('abortado', 'AbortError')),
          )
        }),
    })
    const { widget, ui } = mount()
    widget.open()
    await user.type(ui.getByRole('textbox'), 'Hola{Enter}')
    expect(ui.getByText('Pensando…')).toBeInTheDocument()
    expect(ui.getByRole('log')).toHaveAttribute('aria-busy', 'true')

    await user.click(await ui.findByRole('button', { name: 'Detener' }))
    expect(await ui.findByText('Respuesta detenida.')).toBeInTheDocument()
    expect(ui.getByRole('button', { name: 'Enviar' })).toBeVisible()
  })

  it('no envía preguntas vacías ni demasiado largas', async () => {
    const user = userEvent.setup()
    const { spy } = mockFetch({})
    const { widget, ui } = mount({ max_message_length: 5 })
    widget.open()
    await widget.send('   ')
    await widget.send('demasiado larga')
    expect(spy).not.toHaveBeenCalled()
    expect(ui.getByRole('alert')).toHaveTextContent('máximo 5 caracteres')
    expect(ui.getByRole('textbox')).toHaveAttribute('aria-invalid', 'true')
    await user.type(ui.getByRole('textbox'), 'a')
    expect(ui.queryByRole('alert')).toBeNull()
  })

  it('recupera la conversación al navegar y la olvida con «Nueva conversación»', async () => {
    const user = userEvent.setup()
    new StateStore(BASE).save({
      ...emptyState(),
      open: true,
      conversationId: 'c1',
      session: { token: 'tok', expiresAt: Date.now() + 3_600_000 },
      messages: [
        { role: 'user', content: 'Pregunta anterior' },
        { role: 'assistant', content: 'Respuesta anterior', sources: [SOURCE] },
      ],
    })
    const { shadow, ui } = mount()
    // Abierto, pero sin quitarle el foco a la página.
    expect(ui.getByRole('dialog')).toBeVisible()
    expect(shadow.activeElement).toBeNull()
    expect(ui.getByText('Pregunta anterior')).toBeInTheDocument()
    expect(ui.getByText('Fuentes citadas')).toBeInTheDocument()

    await user.click(ui.getByRole('button', { name: 'Nueva conversación' }))
    expect(ui.queryByText('Pregunta anterior')).toBeNull()
    expect(new StateStore(BASE).load()).toEqual({ ...emptyState(), open: true })
  })
})

describe('sourceLabel', () => {
  it.each([
    [{ page: 2, heading: 'Cap. 1 > 4.2 Altas' }, 'Guía · pág. 2 — 4.2 Altas'],
    [{ filename: 'a.pptx', page: 3 }, 'Guía · diap. 3'],
    [{ heading: 'Solicitud' }, 'Guía — Solicitud'],
    [{ heading: 'Guía' }, 'Guía'],
    [{ title: null }, 'guia.pdf'],
  ])('%j', (overrides, expected) => {
    expect(sourceLabel({ ...SOURCE, title: 'Guía', page: null, ...overrides })).toBe(expected)
  })
})

describe('errorMessage', () => {
  it.each([
    [new WidgetApiError(429, null), 'Demasiadas peticiones'],
    [new WidgetApiError(422, 'El mensaje es demasiado largo'), 'El mensaje es demasiado largo'],
    [new WidgetApiError(500, 'x'), 'No se ha podido conectar'],
    [new TypeError('Failed to fetch'), 'No se ha podido conectar'],
  ])('%s', (error, expected) => {
    expect(errorMessage(error)).toContain(expected)
  })
})
