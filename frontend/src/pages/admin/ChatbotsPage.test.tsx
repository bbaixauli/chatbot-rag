import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { AdminChatbot } from '../../api/chatbots'
import { health, jsonResponse, mockApi, renderApp } from '../../test/utils'

const chatbot = (slug: string, extra: Partial<AdminChatbot> = {}): AdminChatbot => ({
  id: 1,
  slug,
  title: `Título ${slug}`,
  description: '',
  enabled: true,
  is_default: slug === 'general',
  anonymous_allowed: false,
  ldap_group_dn: null,
  documents: 0,
  conversations: 0,
  overrides: {},
  ...extra,
})

function api(overrides: Parameters<typeof mockApi>[0] = {}, list = [chatbot('general')]) {
  return mockApi({
    'GET /health': health,
    'GET /admin/session': () =>
      jsonResponse({ authenticated: true, username: 'admin', enabled: true }),
    'GET /admin/chatbots': () => jsonResponse(list),
    ...overrides,
  })
}

const bodyOf = (mock: ReturnType<typeof mockApi>, method: string, path: string) => {
  const call = mock.mock.calls.find(
    ([url, init]) => url === `/api/v1${path}` && (init?.method ?? 'GET') === method,
  )
  return JSON.parse(call![1]!.body as string) as unknown
}

const called = (mock: ReturnType<typeof mockApi>, path: string) =>
  mock.mock.calls.some(([url]) => url === `/api/v1${path}`)

describe('ChatbotsPage', () => {
  it('lista los chatbots con sus secciones', async () => {
    api({}, [
      chatbot('general', { documents: 1, conversations: 2 }),
      chatbot('rrhh', { enabled: false, ldap_group_dn: 'cn=rrhh', description: 'Permisos' }),
      chatbot('abierto', { anonymous_allowed: true }),
    ])
    renderApp('/admin/chatbots')

    const list = await screen.findByRole('list', { name: 'Chatbots' })
    const [general, rrhh, open] = within(list).getAllByRole('listitem')
    expect(general).toHaveTextContent('Predeterminado')
    expect(general).toHaveTextContent('1 documento · 2 conversaciones')
    // El predeterminado se administra sin indicar ninguno y no se puede borrar.
    expect(within(general).getByRole('link', { name: 'Documentos' })).toHaveAttribute(
      'href',
      '/admin/documents',
    )
    expect(within(general).queryByRole('button', { name: /Eliminar/ })).toBeNull()
    expect(rrhh).toHaveTextContent('Desactivado')
    expect(rrhh).toHaveTextContent('cn=rrhh')
    expect(rrhh).toHaveTextContent('Permisos')
    expect(within(rrhh).getByRole('link', { name: 'Documentos' })).toHaveAttribute(
      'href',
      '/admin/documents?chatbot=rrhh',
    )
    expect(open).toHaveTextContent('Acceso anónimo')
  })

  it('crea un chatbot', async () => {
    const mock = api({
      'POST /admin/chatbots': () => jsonResponse(chatbot('rrhh'), 201),
    })
    renderApp('/admin/chatbots')
    const form = await screen.findByRole('form', { name: 'Nuevo chatbot' })
    await userEvent.type(within(form).getByLabelText('Identificador'), 'rrhh')
    await userEvent.type(within(form).getByLabelText('Título'), 'Recursos humanos')
    await userEvent.click(within(form).getByRole('button', { name: 'Crear chatbot' }))

    expect(await screen.findByRole('status')).toHaveTextContent('«Título rrhh» creado')
    expect(bodyOf(mock, 'POST', '/admin/chatbots')).toEqual({
      slug: 'rrhh',
      title: 'Recursos humanos',
      description: '',
      ldap_group_dn: null,
    })
    expect(within(form).getByLabelText('Identificador')).toHaveValue('')
  })

  it('muestra por qué no se puede crear', async () => {
    api({
      'POST /admin/chatbots': () => jsonResponse({ detail: 'Ya existe un chatbot' }, 409),
    })
    renderApp('/admin/chatbots')
    const form = await screen.findByRole('form', { name: 'Nuevo chatbot' })
    await userEvent.type(within(form).getByLabelText('Identificador'), 'rrhh')
    await userEvent.type(within(form).getByLabelText('Título'), 'R')
    await userEvent.click(within(form).getByRole('button', { name: 'Crear chatbot' }))
    expect(await within(form).findByRole('alert')).toHaveTextContent('Ya existe un chatbot')
    expect(within(form).getByLabelText('Identificador')).toHaveValue('rrhh')
  })

  it('edita un chatbot', async () => {
    const mock = api(
      {
        'PATCH /admin/chatbots/rrhh': () =>
          jsonResponse({ detail: 'Un chatbot no puede ser de un grupo y…' }, 422),
      },
      [chatbot('general'), chatbot('rrhh', { ldap_group_dn: 'cn=a' })],
    )
    renderApp('/admin/chatbots')
    await userEvent.click(await screen.findByRole('button', { name: 'Editar Título rrhh' }))
    const form = screen.getByRole('form', { name: 'Editar Título rrhh' })
    await userEvent.clear(within(form).getByLabelText('Grupo de LDAP (opcional)'))
    await userEvent.click(within(form).getByLabelText('Activado'))
    await userEvent.click(within(form).getByRole('button', { name: 'Guardar' }))

    expect(await within(form).findByRole('alert')).toHaveTextContent('no puede ser de un grupo')
    expect(bodyOf(mock, 'PATCH', '/admin/chatbots/rrhh')).toEqual({
      title: 'Título rrhh',
      description: '',
      ldap_group_dn: null,
      enabled: false,
      overrides: {},
    })
    await userEvent.click(within(form).getByRole('button', { name: 'Cancelar' }))
    expect(screen.queryByRole('form', { name: 'Editar Título rrhh' })).toBeNull()
  })

  it('ajustes propios de búsqueda y del modelo (#163)', async () => {
    const mock = api(
      {
        'GET /admin/config': () =>
          jsonResponse({
            groups: {
              rag: { values: { top_k: 5, min_score: 0.3, detect_document_names: true } },
              llm: { values: { temperature: 0.2 } },
            },
            providers: { llm: [], embeddings: [] },
          }),
        'PATCH /admin/chatbots/rrhh': () =>
          jsonResponse(chatbot('rrhh', { overrides: { top_k: 2, detect_document_names: false } })),
      },
      [chatbot('general'), chatbot('rrhh', { overrides: { min_score: 0.5 } })],
    )
    renderApp('/admin/chatbots')
    // La tarjeta indica que tiene ajustes propios.
    expect(await screen.findByText('Ajustes propios')).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Editar Título rrhh' }))
    const form = screen.getByRole('form', { name: 'Editar Título rrhh' })
    const own = within(form).getByRole('group', {
      name: 'Ajustes propios de búsqueda y del modelo (opcional)',
    })

    // El valor global, de ejemplo; el propio, escrito.
    const topK = within(own).getByLabelText('Fragmentos por pregunta (top-k)')
    await waitFor(() => expect(topK).toHaveAttribute('placeholder', '5 (global)'))
    expect(within(own).getByLabelText('Puntuación mínima (0-1)')).toHaveValue(0.5)
    expect(within(own).getByLabelText('Temperatura')).toHaveAttribute('placeholder', '0.2 (global)')
    const detect = within(own).getByLabelText(
      'Buscar solo en los documentos que nombre la pregunta',
    )
    expect(within(detect).getByRole('option', { name: 'Como la configuración global (Sí)' }))

    // Un valor fuera de rango no se envía (lo marca el propio navegador).
    await userEvent.type(topK, '99')
    await userEvent.click(within(form).getByRole('button', { name: 'Guardar' }))
    expect(topK).toBeInvalid()
    expect(mock.mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(false)

    await userEvent.clear(topK)
    await userEvent.type(topK, '2')
    await userEvent.clear(within(own).getByLabelText('Puntuación mínima (0-1)'))
    await userEvent.selectOptions(detect, 'false')
    await userEvent.click(within(form).getByRole('button', { name: 'Guardar' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Chatbot guardado')
    expect(bodyOf(mock, 'PATCH', '/admin/chatbots/rrhh')).toMatchObject({
      overrides: { top_k: 2, detect_document_names: false },
    })
  })

  it('guarda los cambios', async () => {
    api({ 'PATCH /admin/chatbots/general': () => jsonResponse(chatbot('general')) })
    renderApp('/admin/chatbots')
    await userEvent.click(await screen.findByRole('button', { name: 'Editar Título general' }))
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Chatbot guardado')
  })

  it('solo elimina los vacíos', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const mock = api(
      { 'DELETE /admin/chatbots/vacio': () => jsonResponse({ detail: 'Ya no está vacío' }, 409) },
      [chatbot('general'), chatbot('lleno', { conversations: 1 }), chatbot('vacio')],
    )
    renderApp('/admin/chatbots')
    expect(await screen.findByRole('button', { name: 'Eliminar Título lleno' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Eliminar Título vacio' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Ya no está vacío')
    expect(called(mock, '/admin/chatbots/vacio')).toBe(true)
  })

  it('avisa si no se pueden cargar', async () => {
    api({ 'GET /admin/chatbots': () => jsonResponse({}, 500) })
    renderApp('/admin/chatbots')
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudieron cargar')
  })
})

describe('Chatbot elegido', () => {
  const two = [chatbot('general'), chatbot('rrhh', { enabled: false })]
  const prompt = (content: string) => () =>
    jsonResponse({ content, version_id: null, updated_at: null, is_default: true })

  it('el menú agrupa las secciones y el selector solo cambia las del chatbot (#160)', async () => {
    api({ 'GET /admin/dashboard/*': () => jsonResponse({}) }, two)
    renderApp('/admin/chatbots')
    const nav = await screen.findByRole('navigation', { name: 'Administración' })
    const group = (name: string) =>
      [...within(nav).getByRole('list', { name }).querySelectorAll('a')].map((a) =>
        a.textContent?.trim(),
      )
    await waitFor(() =>
      expect(group('Chatbot')).toEqual([
        'Prompt de sistema',
        'Documentos',
        'Mensaje inicial',
        'Widget',
      ]),
    )
    expect(group('Supervisión')).toEqual(['Cuadro de mando', 'Estado'])
    expect(group('Aplicación')).toEqual(['Chatbots', 'Apariencia', 'Configuración'])
    // El selector está en el menú, junto al grupo del chatbot.
    await userEvent.selectOptions(
      await within(nav).findByRole('combobox', { name: 'Chatbot que se administra' }),
      'rrhh',
    )
    expect(within(nav).getByRole('link', { name: 'Documentos' })).toHaveAttribute(
      'href',
      '/admin/documents?chatbot=rrhh',
    )
    expect(within(nav).getByRole('link', { name: 'Apariencia' })).toHaveAttribute(
      'href',
      '/admin/appearance',
    )
  })

  it('con un solo chatbot no hay selector', async () => {
    const mock = api({
      'GET /admin/prompt': prompt('Uno'),
      'GET /admin/prompt/versions': () => jsonResponse([]),
    })
    renderApp('/admin/prompt')
    expect(await screen.findByDisplayValue('Uno')).toBeVisible()
    await waitFor(() => expect(called(mock, '/admin/chatbots')).toBe(true))
    expect(screen.queryByRole('combobox', { name: 'Chatbot que se administra' })).toBeNull()
  })

  it('al cambiar de chatbot se edita el suyo y se conserva al navegar', async () => {
    const mock = api(
      {
        'GET /admin/prompt': prompt('El general'),
        'GET /admin/prompt/versions': () => jsonResponse([]),
        'GET /admin/prompt?chatbot=rrhh': prompt('El de RRHH'),
        'GET /admin/prompt/versions?chatbot=rrhh': () => jsonResponse([]),
        'PUT /admin/prompt?chatbot=rrhh': prompt('Nuevo'),
      },
      two,
    )
    renderApp('/admin/prompt')
    // Lo escrito sin guardar no pasa al otro chatbot.
    await userEvent.type(await screen.findByDisplayValue('El general'), ' (borrador)')
    await userEvent.selectOptions(await screen.findByLabelText('Chatbot que se administra'), 'rrhh')
    const editor = await screen.findByDisplayValue('El de RRHH')
    expect(screen.getByRole('option', { name: 'Título rrhh (desactivado)' })).toBeInTheDocument()
    await userEvent.type(editor, '!')
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Prompt guardado')
    expect(bodyOf(mock, 'PUT', '/admin/prompt?chatbot=rrhh')).toEqual({ content: 'El de RRHH!' })

    const nav = screen.getByRole('navigation', { name: 'Administración' })
    expect(within(nav).getByRole('link', { name: 'Documentos' })).toHaveAttribute(
      'href',
      '/admin/documents?chatbot=rrhh',
    )
    expect(within(nav).getByRole('link', { name: 'Configuración' })).toHaveAttribute(
      'href',
      '/admin/config',
    )
    await userEvent.selectOptions(screen.getByLabelText('Chatbot que se administra'), '')
    expect(await screen.findByDisplayValue('El general')).toBeVisible()
  })

  it('las secciones piden los datos de su chatbot', async () => {
    const mock = api({}, two)
    for (const [section, paths] of Object.entries({
      documents: ['/admin/documents', '/admin/documents/stats', '/admin/categories'],
      chat: ['/admin/chat-config', '/admin/access'],
      widget: ['/admin/widget'],
    })) {
      const view = renderApp(`/admin/${section}?chatbot=rrhh`)
      for (const path of paths) {
        await waitFor(() => expect(called(mock, `${path}?chatbot=rrhh`), path).toBe(true))
        expect(called(mock, path), path).toBe(false)
      }
      view.unmount()
    }
  })

  it('el código del widget indica el chatbot', async () => {
    api(
      {
        'GET /admin/widget?chatbot=rrhh': () =>
          jsonResponse({
            enabled: false,
            allowed_origins: [],
            title: 'A',
            button_label: 'B',
            position: 'right',
            icon_url: null,
            available: false,
            unavailable_reason: 'x',
          }),
      },
      two,
    )
    renderApp('/admin/widget?chatbot=rrhh')
    expect(await screen.findByText(/data-chatbot="rrhh"/)).toBeVisible()
  })

  it('el cuadro de mando filtra por chatbot', async () => {
    const mock = api({}, two)
    renderApp('/admin/dashboard?from=2026-01-01&to=2026-01-02')
    const base = '/admin/dashboard/summary?from=2026-01-01&to=2026-01-02'
    await waitFor(() => expect(called(mock, base)).toBe(true))
    await userEvent.selectOptions(
      await screen.findByRole('combobox', { name: 'Chatbot' }),
      'general',
    )
    await waitFor(() => expect(called(mock, `${base}&chatbot=general`)).toBe(true))
  })

  it('la auditoría filtra por chatbot', async () => {
    const mock = api(
      {
        'GET /admin/session': () =>
          jsonResponse({
            authenticated: true,
            username: 'luis',
            enabled: true,
            is_admin: false,
            is_auditor: true,
          }),
        'GET /admin/audit/summary': () =>
          jsonResponse({ new_alerts: 0, new_by_severity: {}, running: null, last_run: null }),
        'GET /admin/audit/chatbots': () => jsonResponse(two),
        'GET /admin/audit/*': () => jsonResponse({ total: 0, page: 1, size: 25, items: [] }),
      },
      two,
    )
    const view = renderApp('/admin/audit')
    await userEvent.selectOptions(await screen.findByRole('combobox', { name: 'Chatbot' }), 'rrhh')
    await waitFor(() =>
      expect(
        mock.mock.calls.some(([url]) => /audit\/alerts\?.*chatbot=rrhh/.test(String(url))),
      ).toBe(true),
    )
    view.unmount()
    renderApp('/admin/audit?vista=log')
    await userEvent.selectOptions(await screen.findByRole('combobox', { name: 'Chatbot' }), 'rrhh')
    await userEvent.click(screen.getByRole('button', { name: 'Buscar' }))
    await waitFor(() =>
      expect(mock.mock.calls.some(([url]) => /audit\/log\?.*chatbot=rrhh/.test(String(url)))).toBe(
        true,
      ),
    )
    // Un auditor no consulta la administración de los chatbots.
    expect(called(mock, '/admin/chatbots')).toBe(false)
  })
})
