import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { InstallationStatus, UploadsReport } from '../../api/status'
import { health, jsonResponse, mockApi, renderApp } from '../../test/utils'

const GB = 1024 ** 3

const status = (patch: Partial<InstallationStatus> = {}): InstallationStatus => ({
  ok: true,
  services: { database: 'ok', vector_store: 'ok', embeddings: 'ok' },
  indexing: { documents: 12, pending: 1, processing: 0, error: 0, outdated: 0 },
  storage: {
    kind: 'local',
    location: '/data/uploads',
    data_dir: '/data',
    free_bytes: 40 * GB,
    total_bytes: 100 * GB,
    low_disk: false,
    upload_max_mb: 50,
    proxy_limit_bytes: 60 * 1024 ** 2,
    upload_exceeds_proxy: false,
  },
  version: { app: '0.1.0', database_revision: 'abc123', head_revision: 'abc123', up_to_date: true },
  ...patch,
})

const config = (ocr: boolean, ldap: boolean) => ({
  groups: {
    ocr: { values: { enabled: ocr } },
    users: { values: { auth_mode: ldap ? 'ldap' : 'none' } },
  },
  providers: { llm: [], embeddings: [] },
})

function statusApi(overrides: Parameters<typeof mockApi>[0] = {}) {
  return mockApi({
    'GET /health': health,
    'GET /admin/session': () =>
      jsonResponse({ authenticated: true, username: 'admin', enabled: true }),
    'GET /admin/chatbots': () => jsonResponse([]),
    'GET /admin/status': () => jsonResponse(status()),
    'GET /admin/status?refresh=true': () => jsonResponse(status()),
    'GET /admin/config': () => jsonResponse(config(false, false)),
    ...overrides,
  })
}

const section = async (name: string) => within(await screen.findByRole('region', { name }))

describe('StatusPage', () => {
  it('se accede desde Supervisión y muestra el estado de cada parte', async () => {
    statusApi()
    renderApp('/admin/dashboard')
    const nav = await screen.findByRole('navigation', { name: 'Administración' })
    await userEvent.click(
      within(within(nav).getByRole('list', { name: 'Supervisión' })).getByRole('link', {
        name: 'Estado',
      }),
    )

    expect(await screen.findByRole('heading', { level: 1, name: 'Estado de la instalación' }))
    expect(screen.getByRole('status')).toHaveTextContent('Todo funciona correctamente.')
    const services = await section('Servicios')
    expect(services.getByText('Base de datos').parentElement).toHaveTextContent('Funciona')
    expect(services.getByText('Índice de los documentos')).toBeVisible()
    const indexing = await section('Indexación')
    expect(indexing.getByText('Pendientes').nextSibling).toHaveTextContent('1')
    expect(indexing.getByText('Documentos').nextSibling).toHaveTextContent('12')
    expect(indexing.getByRole('link', { name: 'Ir a Documentos' })).toHaveAttribute(
      'href',
      '/admin/documents',
    )
    const storage = await section('Almacenamiento')
    expect(storage.getByText('En el servidor: /data/uploads')).toBeVisible()
    expect(storage.getByText('40 GB de 100 GB')).toBeVisible()
    expect(storage.getByText('50 MB (límite del proxy: 60 MB)')).toBeVisible()
    expect((await section('Versión')).getByText('abc123 (al día)')).toBeVisible()
    expect(document.title).toMatch(/^Estado de la instalación/)
  })

  it('señala los problemas', async () => {
    statusApi({
      'GET /admin/status': () =>
        jsonResponse(
          status({
            ok: false,
            services: { database: 'ok', vector_store: 'error', embeddings: 'ok' },
            indexing: { documents: 3, pending: 0, processing: 0, error: 2, outdated: 1 },
            storage: {
              kind: 's3',
              location: 'http://rustfs:9000 · bucket «docs» · prefijo «a/»',
              data_dir: '/data',
              free_bytes: 1 * GB,
              total_bytes: 100 * GB,
              low_disk: true,
              upload_max_mb: 100,
              proxy_limit_bytes: 60 * 1024 ** 2,
              upload_exceeds_proxy: true,
            },
            version: {
              app: '0.2.0',
              database_revision: 'viejo',
              head_revision: 'nuevo',
              up_to_date: false,
            },
          }),
        ),
    })
    renderApp('/admin/status')

    expect(await screen.findByRole('status')).toHaveTextContent('Hay aspectos que revisar')
    const services = await section('Servicios')
    expect(services.getByText('Índice de los documentos').parentElement).toHaveTextContent(
      'No responde',
    )
    expect((await section('Indexación')).getByText('Con error').nextSibling).toHaveClass(
      'text-aviso',
    )
    const storage = await section('Almacenamiento')
    expect(storage.getByText(/S3: http:\/\/rustfs:9000/)).toBeVisible()
    expect(storage.getByText(/Queda poco espacio/)).toBeVisible()
    expect(storage.getByText(/Supera el límite del proxy/)).toBeVisible()
    expect((await section('Versión')).getByText(/esta versión necesita nuevo/)).toBeVisible()
  })

  it('«Probar todo» lanza las pruebas que corresponden y muestra el resultado', async () => {
    const tested: string[] = []
    const check = (group: string, ok: boolean, detail: string) => () => {
      tested.push(group)
      return jsonResponse({ ok, detail })
    }
    statusApi({
      'GET /admin/config': () => jsonResponse(config(true, true)),
      'POST /admin/config/llm/test': check('llm', true, 'El modelo «m» responde: «OK»'),
      'POST /admin/config/embeddings/test': check('embeddings', true, 'Vectores de 256'),
      'POST /admin/config/ocr/test': check('ocr', false, 'El modelo no admite imágenes'),
      'POST /admin/config/users/test': check('users', true, 'Conectado al directorio'),
    })
    renderApp('/admin/status')
    const services = await section('Servicios')
    // Hasta probarlos, el modelo, el OCR y el directorio no tienen estado.
    await waitFor(() => expect(services.getByText('OCR')).toBeVisible())
    expect(services.getByText('Modelo de lenguaje').parentElement).toHaveTextContent('—')

    await userEvent.click(services.getByRole('button', { name: 'Probar todo' }))

    expect(await services.findByText('El modelo «m» responde: «OK»')).toBeVisible()
    expect(tested).toEqual(['llm', 'embeddings', 'ocr', 'users'])
    expect(services.getByText('OCR').parentElement).toHaveTextContent('No responde')
    expect(services.getByText('El modelo no admite imágenes')).toBeVisible()
    expect(services.getByText('Directorio LDAP').parentElement).toHaveTextContent('Funciona')
  })

  it('sin OCR ni LDAP solo prueba el modelo y los embeddings', async () => {
    const tested: string[] = []
    statusApi({
      'POST /admin/config/*': (_init, url) => {
        tested.push(url.split('/').at(-2) ?? '')
        return jsonResponse({ ok: true, detail: 'bien' })
      },
    })
    renderApp('/admin/status')
    const services = await section('Servicios')
    await userEvent.click(services.getByRole('button', { name: 'Probar todo' }))
    await waitFor(() => expect(tested).toEqual(['llm', 'embeddings']))
    expect(services.queryByText('OCR')).toBeNull()
  })

  it('vuelve a comprobar sin usar lo guardado', async () => {
    const api = statusApi()
    renderApp('/admin/status')
    await userEvent.click(await screen.findByRole('button', { name: 'Volver a comprobar' }))
    await waitFor(() =>
      expect(api).toHaveBeenCalledWith('/api/v1/admin/status?refresh=true', expect.anything()),
    )
  })

  it('revisa los originales y borra los abandonados tras confirmar', async () => {
    const reports: UploadsReport[] = [
      {
        stale_temps: 1,
        orphans: 2,
        missing: [{ id: 'd1', filename: 'perdido.pdf' }],
        missing_count: 1,
        removable: 3,
      },
      { stale_temps: 0, orphans: 0, missing: [], missing_count: 0, removable: 0 },
    ]
    let cleaned = 0
    statusApi({
      'POST /admin/status/uploads': () => jsonResponse(reports.shift()),
      'POST /admin/status/uploads/clean': () => {
        cleaned += 1
        return jsonResponse({ removed: 3 })
      },
    })
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true)
    renderApp('/admin/status')
    const storage = await section('Almacenamiento')

    await userEvent.click(storage.getByRole('button', { name: 'Revisar los originales' }))
    expect(await storage.findByText('1 subida que no terminó')).toBeVisible()
    expect(storage.getByText('2 ficheros sin documento')).toBeVisible()
    expect(storage.getByText(/1 documento sin su original.*perdido\.pdf/)).toBeVisible()

    const clean = storage.getByRole('button', { name: 'Borrar 3 ficheros abandonados' })
    await userEvent.click(clean)
    expect(confirm).toHaveBeenCalledWith(
      '¿Borrar los 3 ficheros abandonados? No son de ningún documento.',
    )
    expect(cleaned).toBe(0)
    await userEvent.click(clean)
    expect(await storage.findByText('3 ficheros borrados.')).toBeVisible()
    expect(cleaned).toBe(1)

    await userEvent.click(storage.getByRole('button', { name: 'Revisar los originales' }))
    expect(await storage.findByText('Los originales están bien.')).toBeVisible()
  })

  it('muestra los errores', async () => {
    statusApi({ 'POST /admin/status/uploads': () => jsonResponse({}, 500) })
    renderApp('/admin/status')
    const storage = await section('Almacenamiento')
    await userEvent.click(storage.getByRole('button', { name: 'Revisar los originales' }))
    expect(await storage.findByRole('alert')).toHaveTextContent('No se pudo completar la acción.')
  })

  it('indica si no se puede cargar', async () => {
    statusApi({ 'GET /admin/status': () => jsonResponse({}, 500) })
    renderApp('/admin/status')
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'No se pudo cargar el estado de la instalación.',
    )
  })
})
