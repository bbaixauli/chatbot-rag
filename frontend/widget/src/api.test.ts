import { describe, expect, it } from 'vitest'
import { BASE, config, json, mockFetch, sse } from '../test/helpers'
import { type Source, WidgetApiError, WidgetClient } from './api'

const source = (overrides: Partial<Source> = {}): Source => ({
  number: 1,
  document_id: 'd1',
  filename: 'guia.pdf',
  title: 'Guía',
  url: null,
  page: null,
  heading: null,
  snippet: '',
  cited: true,
  ...overrides,
})

describe('WidgetClient', () => {
  it('pide la configuración sin enviar cookies', async () => {
    const { calls } = mockFetch({ 'GET /config': () => json(config()) })
    expect((await new WidgetClient(BASE).config()).title).toBe('Asistente de RR. HH.')
    expect(calls[0].init?.credentials).toBe('omit')
  })

  it('indica el chatbot en todas las peticiones', async () => {
    const { calls } = mockFetch({
      'GET /config?chatbot=rrhh': () => json(config()),
      'POST /session?chatbot=rrhh': () => json({ token: 't', expires_in: 1 }),
      'POST /chat?chatbot=rrhh': () => sse([['done', { message_id: 1 }]]),
    })
    const client = new WidgetClient(BASE, Date.now, 'rrhh')
    await client.config()
    const session = await client.newSession()
    for await (const e of client.chat(session, 'hola', null)) expect(e.event).toBe('done')
    expect(calls).toHaveLength(3)
  })

  it('las sesiones caducan según expires_in, con margen', async () => {
    mockFetch({ 'POST /session': () => json({ token: 't', expires_in: 3600 }) })
    let now = 1_000
    const client = new WidgetClient(BASE, () => now)
    const session = await client.newSession()
    expect(session).toEqual({ token: 't', expiresAt: 3_601_000 })
    expect(client.isValid(session)).toBe(true)
    now = 3_601_000 - 30_000
    expect(client.isValid(session)).toBe(false)
    expect(client.isValid(null)).toBe(false)
  })

  it('envía el token y devuelve los eventos', async () => {
    const { calls } = mockFetch({
      'POST /chat': () =>
        sse([
          ['conversation', { id: 'c1' }],
          ['token', { content: 'Hola' }],
        ]),
    })
    const events = []
    for await (const e of new WidgetClient(BASE).chat({ token: 't', expiresAt: 0 }, 'hola', 'c0')) {
      events.push(e)
    }
    expect(events).toEqual([
      { event: 'conversation', data: { id: 'c1' } },
      { event: 'token', data: { content: 'Hola' } },
    ])
    const init = calls[0].init!
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer t')
    expect(JSON.parse(init.body as string)).toEqual({ message: 'hola', conversation_id: 'c0' })
  })

  it('los errores llevan el estado y el detalle, si lo hay', async () => {
    mockFetch({
      'GET /config': [
        () => json({ detail: 'No disponible' }, 403),
        () => new Response('x', { status: 502 }),
      ],
    })
    const client = new WidgetClient(BASE)
    await expect(client.config()).rejects.toMatchObject({ status: 403, detail: 'No disponible' })
    const error = await client.config().catch((e: unknown) => e)
    expect(error).toBeInstanceOf(WidgetApiError)
    expect(error).toMatchObject({ status: 502, detail: null, message: 'HTTP 502' })
  })

  it('enlaza las fuentes al original firmado, a la web o a nada', () => {
    const client = new WidgetClient(BASE)
    expect(
      client.sourceHref(source({ file_url: '/api/v1/widget/documents/d1/file?t=x', page: 3 })),
    ).toBe(`${BASE}/api/v1/widget/documents/d1/file?t=x#page=3`)
    expect(client.sourceHref(source({ filename: 'a.docx', page: 3, file_url: '/f' }))).toBe(
      `${BASE}/f`,
    )
    expect(client.sourceHref(source({ url: 'https://web.es/p' }))).toBe('https://web.es/p')
    expect(client.sourceHref(source())).toBeNull()
  })
})
