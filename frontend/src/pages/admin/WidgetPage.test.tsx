import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { AccessConfig, AdminSession } from '../../api/admin'
import type { AdminWidget, WidgetSettings } from '../../api/widget'
import { health, jsonResponse, mockApi, renderApp } from '../../test/utils'

const admin: AdminSession = { authenticated: true, username: 'admin', enabled: true }

const widget = (overrides: Partial<AdminWidget> = {}): AdminWidget => ({
  enabled: false,
  allowed_origins: [],
  title: 'Asistente',
  button_label: 'Abrir el chat',
  position: 'right',
  icon_url: null,
  available: false,
  unavailable_reason: 'El widget no está activado',
  ...overrides,
})

const access = (overrides: Partial<AccessConfig> = {}): AccessConfig => ({
  mode: 'none',
  anonymous_allowed: false,
  private_sessions: true,
  ...overrides,
})

function api(overrides: Parameters<typeof mockApi>[0] = {}) {
  return mockApi({
    'GET /health': health,
    'GET /conversations': () => jsonResponse([]),
    'GET /admin/session': () => jsonResponse(admin),
    'GET /admin/widget': () => jsonResponse(widget()),
    'GET /admin/access': () => jsonResponse(access()),
    ...overrides,
  })
}

afterEach(() => {
  document.querySelector('[data-chatbot-widget]')?.remove()
  delete window.__chatbotWidget
})

describe('WidgetPage', () => {
  it('se accede desde la navegación y muestra por qué no funciona', async () => {
    api()
    renderApp('/admin/prompt')
    await userEvent.click(await screen.findByRole('link', { name: 'Widget' }))

    expect(await screen.findByRole('heading', { level: 1 })).toHaveTextContent(
      'Widget para otras webs',
    )
    expect(
      screen.getByText('El widget no funciona ahora mismo: el widget no está activado.'),
    ).toBeVisible()
    expect(screen.getByLabelText('Activar el widget')).not.toBeChecked()
    expect(screen.getByRole('button', { name: 'Mostrar el widget en esta página' })).toBeDisabled()
  })

  it('avisa de que hace falta el acceso anónimo, con enlace para configurarlo', async () => {
    api({
      'GET /admin/access': () => jsonResponse(access({ mode: 'ldap' })),
      'GET /admin/widget': () =>
        jsonResponse(widget({ unavailable_reason: 'El acceso anónimo no está permitido' })),
    })
    renderApp('/admin/widget')

    expect(await screen.findByText(/necesita que esté permitido el acceso anónimo/)).toBeVisible()
    expect(screen.getByRole('link', { name: 'Configurar el acceso al chat' })).toHaveAttribute(
      'href',
      '/admin/chat',
    )
  })

  it('guarda la configuración, con los orígenes normalizados por el servidor', async () => {
    let sent: WidgetSettings | null = null
    api({
      'PUT /admin/widget': (init) => {
        sent = JSON.parse(init!.body as string) as WidgetSettings
        return jsonResponse(
          widget({
            ...sent,
            allowed_origins: ['https://www.org.es', 'http://intranet:8080'],
            available: true,
            unavailable_reason: null,
          }),
        )
      },
    })
    renderApp('/admin/widget')
    await userEvent.click(await screen.findByLabelText('Activar el widget'))
    await userEvent.type(
      screen.getByLabelText('Orígenes permitidos'),
      'https://www.org.es/\n\n  http://intranet:8080  ',
    )
    const title = screen.getByLabelText('Título del panel')
    await userEvent.clear(title)
    await userEvent.type(title, 'Ayuda')
    await userEvent.click(screen.getByLabelText('Abajo a la izquierda'))
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }))

    expect(await screen.findByText('Configuración guardada.')).toBeVisible()
    expect(sent).toEqual({
      enabled: true,
      allowed_origins: ['https://www.org.es/', 'http://intranet:8080'],
      title: 'Ayuda',
      button_label: 'Abrir el chat',
      position: 'left',
    })
    expect(screen.getByLabelText('Orígenes permitidos')).toHaveValue(
      'https://www.org.es\nhttp://intranet:8080',
    )
    expect(screen.getByText(/El widget está activo/)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Mostrar el widget en esta página' })).toBeEnabled()
  })

  it('muestra el motivo si el servidor rechaza la configuración', async () => {
    api({
      'PUT /admin/widget': () =>
        jsonResponse({ detail: 'Indica al menos un origen permitido para activar el widget' }, 422),
    })
    renderApp('/admin/widget')
    await userEvent.click(await screen.findByLabelText('Activar el widget'))
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Indica al menos un origen permitido',
    )
  })

  it('sube, rechaza y quita el icono', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    let reject = true
    api({
      'PUT /admin/widget/icon': () =>
        reject
          ? jsonResponse({ detail: 'Formato no admitido: usa SVG, PNG o WebP' }, 422)
          : jsonResponse(widget({ icon_url: '/api/v1/widget/icon?v=abc' })),
      'DELETE /admin/widget/icon': () => jsonResponse(widget()),
    })
    renderApp('/admin/widget')
    const input = await screen.findByLabelText('Subir un icono')
    expect(screen.getByText('Se usa el icono por defecto.')).toBeVisible()

    await userEvent.upload(input, new File(['GIF'], 'i.gif', { type: 'image/gif' }), {
      applyAccept: false,
    })
    expect(await screen.findByRole('alert')).toHaveTextContent('Formato no admitido')

    reject = false
    await userEvent.upload(input, new File(['<svg/>'], 'i.svg', { type: 'image/svg+xml' }))
    expect(await screen.findByRole('img', { name: 'Icono actual' })).toHaveAttribute(
      'src',
      '/api/v1/widget/icon?v=abc',
    )

    await userEvent.click(screen.getByRole('button', { name: 'Usar el icono por defecto' }))
    expect(await screen.findByText('Se usa el icono por defecto.')).toBeVisible()
  })

  it('muestra el código para incluirlo y lo copia', async () => {
    const writeText = vi.fn().mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error())
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    api()
    renderApp('/admin/widget')
    const snippet = `<script src="${window.location.origin}/widget/chatbot.js" async></script>`

    expect(await screen.findByText(snippet)).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Copiar el código' }))
    expect(writeText).toHaveBeenCalledWith(snippet)
    expect(await screen.findByText('Código copiado.')).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Copiar el código' }))
    expect(await screen.findByText(/No se pudo copiar/)).toBeVisible()
  })

  it('muestra y quita la vista previa del widget en la página', async () => {
    const origin = window.location.origin
    api({
      'GET /admin/widget': () =>
        jsonResponse(widget({ available: true, unavailable_reason: null })),
      [`GET ${origin}/widget/config`]: () =>
        jsonResponse({
          title: 'Asistente',
          button_label: 'Abrir el chat de prueba',
          position: 'right',
          icon_url: null,
          app_name: 'Chatbot',
          ai_notice: '',
          welcome_message: null,
          suggested_questions: [],
          colors: {},
          font_sans: 'Arial',
          max_message_length: 2000,
        }),
    })
    renderApp('/admin/widget')
    await userEvent.click(
      await screen.findByRole('button', { name: 'Mostrar el widget en esta página' }),
    )

    await waitFor(() => expect(document.querySelector('[data-chatbot-widget]')).not.toBeNull())
    const host = document.querySelector('[data-chatbot-widget]')!
    const shadow = within(host.shadowRoot as unknown as HTMLElement)
    expect(shadow.getByRole('button', { name: 'Abrir el chat de prueba' })).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Quitar el widget de esta página' }))
    await waitFor(() => expect(document.querySelector('[data-chatbot-widget]')).toBeNull())
  })

  it('avisa si la vista previa no se puede mostrar', async () => {
    vi.spyOn(console, 'info').mockImplementation(() => {})
    api({
      'GET /admin/widget': () =>
        jsonResponse(widget({ available: true, unavailable_reason: null })),
      [`GET ${window.location.origin}/widget/config`]: () => jsonResponse({ detail: 'No' }, 403),
    })
    renderApp('/admin/widget')
    await userEvent.click(
      await screen.findByRole('button', { name: 'Mostrar el widget en esta página' }),
    )
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo mostrar el widget.')
  })

  it('informa si no se puede cargar', async () => {
    api({ 'GET /admin/widget': () => jsonResponse({}, 500) })
    renderApp('/admin/widget')
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'No se pudo cargar la configuración del widget.',
    )
  })
})
