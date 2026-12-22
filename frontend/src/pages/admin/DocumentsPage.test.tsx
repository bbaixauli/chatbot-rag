import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Category, DocumentItem, IndexStats, UploadResult } from '../../api/documents'
import type { DocumentSource } from '../../api/sources'
import { health, jsonResponse, mockApi, renderApp } from '../../test/utils'
import { formatBytes } from '../../utils/format'

const doc = (id: string, filename: string, patch: Partial<DocumentItem> = {}): DocumentItem => ({
  id,
  filename,
  title: filename,
  category_id: null,
  kind: 'markdown',
  size_bytes: 2048,
  status: 'ready',
  chunk_count: 3,
  error: null,
  embedding_model: 'fake',
  chunk_size_chars: 3000,
  chunk_overlap_chars: 400,
  uploaded_by: 'admin',
  created_at: '2026-11-17T10:00:00Z',
  updated_at: '2026-11-17T10:00:00Z',
  outdated: false,
  ...patch,
})

const statsFor = (docs: DocumentItem[]): IndexStats => ({
  documents: docs.length,
  chunks: docs.filter((d) => d.status === 'ready').reduce((n, d) => n + d.chunk_count, 0),
  by_status: {},
  embedding_model: 'bge-m3',
  outdated: docs.filter((d) => d.outdated).length,
})

function documentsApi(
  initial: DocumentItem[],
  overrides: Parameters<typeof mockApi>[0] = {},
  categories: Category[] = [],
) {
  const state = { docs: initial, categories }
  const api = mockApi({
    'GET /health': health,
    'GET /admin/session': () =>
      jsonResponse({ authenticated: true, username: 'admin', enabled: true }),
    'GET /admin/documents': () => jsonResponse(state.docs),
    'GET /admin/documents/stats': () => jsonResponse(statsFor(state.docs)),
    'GET /admin/categories': () => jsonResponse(state.categories),
    ...overrides,
  })
  return { api, state }
}

const rrhh: Category = { id: 1, name: 'Recursos humanos', documents: 1 }
const calidad: Category = { id: 2, name: 'Calidad', documents: 0 }

const file = (name: string, content = '# hola') => new File([content], name)

describe('formatBytes', () => {
  it.each([
    [512, '512 B'],
    [2048, '2 KB'],
    [1536 * 1024, '1,5 MB'],
    [5 * 1024 ** 4, '5120 GB'], // en español, 4 cifras van sin separador de miles
  ])('%d → %s', (bytes, text) => expect(formatBytes(bytes)).toBe(text))
})

describe('DocumentsPage', () => {
  it('muestra estadísticas, tabla y estado vacío', async () => {
    documentsApi([
      doc('1', 'guia.md'),
      doc('2', 'roto.pdf', { kind: 'pdf', status: 'error', error: 'Sin texto (OCR)' }),
    ])
    renderApp('/admin/documents')

    expect(await screen.findByTestId('index-stats')).toHaveTextContent(
      '2 documentos · 3 fragmentos indexados · Modelo de embeddings: bge-m3',
    )
    const row = screen.getByRole('row', { name: /roto\.pdf/ })
    expect(within(row).getByText('Error')).toBeVisible()
    expect(within(row).getByText('Sin texto (OCR)')).toBeVisible()
    expect(within(row).getAllByText('—')).toHaveLength(2) // sin categoría ni fragmentos
    const link = screen.getByRole('link', { name: 'Descargar guia.md' })
    expect(link).toHaveAttribute('href', '/api/v1/admin/documents/1/file')
    expect(screen.getByRole('row', { name: /guia\.md/ })).toHaveTextContent('2 KB')
  })

  it('avisa de los documentos desactualizados y los reindexa', async () => {
    const { state, api } = documentsApi([doc('1', 'a.md'), doc('2', 'b.md', { outdated: true })], {
      'POST /admin/documents/reindex-outdated': () => {
        state.docs = state.docs.map((d) => ({ ...d, outdated: false }))
        return jsonResponse({ scheduled: 1 })
      },
    })
    renderApp('/admin/documents')

    expect(await screen.findByText(/1 documento está desactualizado/)).toBeInTheDocument()
    expect(screen.getByRole('row', { name: /b\.md/ })).toHaveTextContent('Desactualizado')
    expect(screen.getByRole('row', { name: /a\.md/ })).not.toHaveTextContent('Desactualizado')

    await userEvent.click(screen.getByRole('button', { name: 'Reindexar desactualizados' }))

    await waitFor(() => expect(screen.queryByText(/está desactualizado/)).toBeNull())
    expect(api).toHaveBeenCalledWith(
      '/api/v1/admin/documents/reindex-outdated',
      expect.objectContaining({ method: 'POST' }),
    )
    expect(screen.getByRole('button', { name: 'Reindexar desactualizados' })).toBeDisabled()
  })

  it('muestra el título, el fichero y la categoría', async () => {
    documentsApi(
      [doc('1', 'nor13.pdf', { title: 'Normativa de acceso', kind: 'pdf', category_id: 1 })],
      {},
      [rrhh],
    )
    renderApp('/admin/documents')

    const row = await screen.findByRole('row', { name: /Normativa de acceso/ })
    expect(row).toHaveTextContent('nor13.pdf')
    expect(row).toHaveTextContent('Recursos humanos')
    const link = within(row).getByRole('link', { name: 'Descargar Normativa de acceso' })
    expect(link).toHaveAttribute('download', 'nor13.pdf')
  })

  it('sube con la categoría y el nombre del fichero como título', async () => {
    let sent: FormData | undefined
    documentsApi(
      [],
      {
        'POST /admin/documents': (init) => {
          sent = init!.body as FormData
          return jsonResponse([
            { filename: 'a.md', document: doc('a', 'a.md'), duplicate: false, error: null },
          ])
        },
      },
      [rrhh],
    )
    renderApp('/admin/documents')

    await screen.findAllByRole('option', { name: 'Recursos humanos' })
    await userEvent.selectOptions(
      await screen.findByRole('combobox', { name: 'Categoría de los documentos que subas' }),
      'Recursos humanos',
    )
    await userEvent.click(
      screen.getByRole('checkbox', { name: 'Usar el nombre del fichero como título' }),
    )
    await userEvent.upload(screen.getByTestId('file-input'), file('a.md'))

    await waitFor(() => expect(sent).toBeDefined())
    expect(sent!.get('category_id')).toBe('1')
    expect(sent!.get('use_filename')).toBe('true')
  })

  it('por defecto sube sin categoría y con el título de los metadatos', async () => {
    let sent: FormData | undefined
    documentsApi([], {
      'POST /admin/documents': (init) => {
        sent = init!.body as FormData
        return jsonResponse([
          { filename: 'a.md', document: doc('a', 'a.md'), duplicate: false, error: null },
        ])
      },
    })
    renderApp('/admin/documents')

    await userEvent.upload(await screen.findByTestId('file-input'), file('a.md'))

    await waitFor(() => expect(sent).toBeDefined())
    expect(sent!.has('category_id')).toBe(false)
    expect(sent!.has('use_filename')).toBe(false)
  })

  it('edita el título y la categoría de un documento', async () => {
    let body: unknown
    const { state } = documentsApi(
      [doc('1', 'nor13.pdf', { title: 'Normativa', kind: 'pdf' })],
      {
        'PATCH /admin/documents/1': (init) => {
          body = JSON.parse(init!.body as string)
          state.docs = [{ ...state.docs[0], title: 'Normativa de acceso', category_id: 2 }]
          return jsonResponse(state.docs[0])
        },
      },
      [rrhh, calidad],
    )
    renderApp('/admin/documents')

    await userEvent.click(await screen.findByRole('button', { name: 'Editar: Normativa' }))
    const form = screen.getByRole('form', { name: 'Editar «Normativa»' })
    const title = within(form).getByRole('textbox', { name: 'Título' })
    expect(title).toHaveAccessibleDescription('Fichero: nor13.pdf')
    await userEvent.click(within(form).getByRole('button', { name: 'Usar el nombre del fichero' }))
    expect(title).toHaveValue('nor13.pdf')
    await userEvent.clear(title)
    await userEvent.type(title, '  Normativa de acceso ')
    await userEvent.selectOptions(
      within(form).getByRole('combobox', { name: 'Categoría' }),
      'Calidad',
    )
    await userEvent.click(within(form).getByRole('button', { name: 'Guardar' }))

    expect(await screen.findByRole('row', { name: /Normativa de acceso/ })).toHaveTextContent(
      'Calidad',
    )
    expect(body).toEqual({ title: 'Normativa de acceso', category_id: 2 })
    expect(screen.queryByRole('form', { name: /Editar/ })).toBeNull()
  })

  it('cancela la edición y no guarda un título vacío', async () => {
    const { api } = documentsApi([doc('1', 'a.md')])
    renderApp('/admin/documents')

    await userEvent.click(await screen.findByRole('button', { name: 'Editar: a.md' }))
    const form = screen.getByRole('form', { name: 'Editar «a.md»' })
    await userEvent.clear(within(form).getByRole('textbox', { name: 'Título' }))
    expect(within(form).getByRole('button', { name: 'Guardar' })).toBeDisabled()
    await userEvent.click(within(form).getByRole('button', { name: 'Cancelar' }))

    expect(screen.queryByRole('form', { name: /Editar/ })).toBeNull()
    expect(api.mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(false)
  })

  it('cambia el título pulsando en él: Intro guarda, Escape cancela (#139)', async () => {
    const bodies: unknown[] = []
    const { state, api } = documentsApi([doc('1', 'nor13.pdf', { title: 'Normativa' })], {
      'PATCH /admin/documents/1': (init) => {
        const body = JSON.parse(init!.body as string) as { title: string }
        bodies.push(body)
        state.docs = [{ ...state.docs[0], title: body.title }]
        return jsonResponse(state.docs[0])
      },
    })
    renderApp('/admin/documents')

    // Escape: no guarda y el foco vuelve al título.
    const title = await screen.findByRole('button', { name: 'Cambiar el título: Normativa' })
    await userEvent.click(title)
    let input = screen.getByRole('textbox', { name: 'Nuevo título de «Normativa»' })
    expect(input).toHaveFocus()
    expect(input).toHaveValue('Normativa')
    expect(input).toHaveAccessibleDescription('Intro para guardar, Escape para cancelar.')
    await userEvent.type(input, ' cambiada{Escape}')
    expect(screen.queryByRole('textbox', { name: /Nuevo título/ })).toBeNull()
    expect(screen.getByRole('button', { name: 'Cambiar el título: Normativa' })).toHaveFocus()

    // Vacío: no se puede guardar.
    await userEvent.click(screen.getByRole('button', { name: 'Cambiar el título: Normativa' }))
    input = screen.getByRole('textbox', { name: 'Nuevo título de «Normativa»' })
    await userEvent.clear(input)
    expect(screen.getByRole('button', { name: 'Guardar' })).toBeDisabled()
    await userEvent.type(input, '   {Enter}')
    expect(api.mock.calls.some(([, init]) => init?.method === 'PATCH')).toBe(false)

    // Intro: guarda el título sin espacios sobrantes.
    await userEvent.clear(input)
    await userEvent.type(input, ' Normativa de acceso {Enter}')
    expect(
      await screen.findByRole('button', { name: 'Cambiar el título: Normativa de acceso' }),
    ).toHaveFocus()
    expect(bodies).toEqual([{ title: 'Normativa de acceso' }])
    // La descarga sigue disponible en su botón.
    expect(screen.getByRole('link', { name: 'Descargar Normativa de acceso' })).toHaveTextContent(
      'Descargar',
    )
  })

  it('muestra el error al cambiar el título en línea', async () => {
    documentsApi([doc('1', 'a.md')], {
      'PATCH /admin/documents/1': () =>
        jsonResponse({ detail: 'El título no puede estar vacío' }, 422),
    })
    renderApp('/admin/documents')
    await userEvent.click(await screen.findByRole('button', { name: 'Cambiar el título: a.md' }))
    const input = screen.getByRole('textbox', { name: 'Nuevo título de «a.md»' })
    await userEvent.type(input, 'x{Enter}')
    expect(await screen.findByRole('alert')).toHaveTextContent('El título no puede estar vacío')
    expect(input).toBeVisible()
  })

  it('recorta los nombres largos y los muestra enteros al pasar el ratón (#139)', async () => {
    const long = `${'informe-anual-de-actividad-'.repeat(4)}2026.pdf`
    documentsApi([
      doc('1', long, { title: 'Informe anual' }),
      doc('2', 'web.html', {
        kind: 'web',
        source_url: `https://intranet.ejemplo.org/${'normas/'.repeat(10)}`,
      }),
    ])
    renderApp('/admin/documents')

    const file = await screen.findByText(long)
    expect(file).toHaveClass('truncate')
    expect(file).toHaveAttribute('title', long)
    const title = screen.getByRole('button', { name: 'Cambiar el título: Informe anual' })
    expect(title).toHaveClass('truncate')
    expect(title).toHaveAttribute('title', 'Informe anual')
    const url = screen.getByRole('link', { name: /^Abrir https:\/\/intranet/ })
    expect(url.parentElement).toHaveClass('truncate')
    expect(url.parentElement).toHaveAttribute('title', expect.stringContaining('normas/normas'))
  })

  it('cambia la categoría, reindexa y elimina varios documentos a la vez (#139)', async () => {
    const calls: { url: string; body: unknown }[] = []
    const { state } = documentsApi(
      [doc('1', 'a.md'), doc('2', 'b.md'), doc('3', 'c.md')],
      {
        'POST /admin/documents/bulk': (init, url) => {
          const body = JSON.parse(init!.body as string) as {
            ids: string[]
            action: string
            category_id?: number | null
          }
          calls.push({ url, body })
          if (body.action === 'category') {
            state.docs = state.docs.map((d) =>
              body.ids.includes(d.id) ? { ...d, category_id: body.category_id ?? null } : d,
            )
            return jsonResponse({ affected: body.ids.length, skipped: [] })
          }
          if (body.action === 'reindex') return jsonResponse({ affected: 1, skipped: ['3'] })
          state.docs = state.docs.filter((d) => !body.ids.includes(d.id))
          return jsonResponse({ affected: body.ids.length, skipped: [] })
        },
      },
      [rrhh, calidad],
    )
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true)
    renderApp('/admin/documents')

    // Sin selección no hay barra de acciones.
    const all = await screen.findByRole('checkbox', {
      name: 'Seleccionar todos los documentos de la lista',
    })
    expect(screen.queryByRole('group', { name: /seleccionados/ })).toBeNull()
    await userEvent.click(screen.getByRole('checkbox', { name: 'Seleccionar «a.md»' }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Seleccionar «b.md»' }))
    expect(all).toBePartiallyChecked()
    const bar = screen.getByRole('group', {
      name: 'Acciones sobre los documentos seleccionados',
    })
    expect(bar).toHaveTextContent('2 documentos seleccionados')

    // Categoría.
    await userEvent.selectOptions(
      within(bar).getByRole('combobox', { name: 'Nueva categoría' }),
      'Calidad',
    )
    await userEvent.click(within(bar).getByRole('button', { name: 'Cambiar categoría' }))
    expect(await screen.findByRole('status')).toHaveTextContent(
      'Categoría cambiada en 2 documentos',
    )
    expect(calls[0].body).toEqual({ ids: ['1', '2'], action: 'category', category_id: 2 })
    expect(screen.getByRole('row', { name: /a\.md/ })).toHaveTextContent('Calidad')
    // Tras la acción se quita la selección.
    expect(screen.queryByRole('group', { name: /seleccionados/ })).toBeNull()
    expect(all).not.toBeChecked()

    // Reindexar todos: se indica los que ya se estaban indexando.
    await userEvent.click(all)
    expect(all).toBeChecked()
    await userEvent.click(screen.getByRole('button', { name: 'Reindexar' }))
    expect(await screen.findByRole('status')).toHaveTextContent(
      '1 documento enviado a reindexar (1 ya se estaba indexando).',
    )
    expect(calls[1].body).toEqual({ ids: ['1', '2', '3'], action: 'reindex' })

    // Eliminar: pide confirmación con el número de documentos.
    await userEvent.click(screen.getByRole('checkbox', { name: 'Seleccionar «a.md»' }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Seleccionar «c.md»' }))
    await userEvent.click(screen.getByRole('button', { name: 'Eliminar' }))
    expect(confirm).toHaveBeenLastCalledWith(
      '¿Eliminar los 2 documentos seleccionados? El asistente dejará de usarlos en sus respuestas.',
    )
    expect(calls).toHaveLength(2)
    await userEvent.click(screen.getByRole('button', { name: 'Eliminar' }))
    expect(await screen.findByRole('status')).toHaveTextContent('2 documentos eliminados.')
    expect(calls[2].body).toEqual({ ids: ['1', '3'], action: 'delete' })
    await waitFor(() => expect(screen.queryByRole('row', { name: /a\.md/ })).toBeNull())
    expect(screen.getByRole('row', { name: /b\.md/ })).toBeVisible()
  })

  it('descarta la selección al cambiar el filtro y muestra los errores (#139)', async () => {
    documentsApi(
      [doc('1', 'a.md', { category_id: 1 }), doc('2', 'b.md')],
      { 'POST /admin/documents/bulk': () => jsonResponse({}, 500) },
      [rrhh],
    )
    renderApp('/admin/documents')

    await userEvent.click(await screen.findByRole('checkbox', { name: 'Seleccionar «a.md»' }))
    await userEvent.click(screen.getByRole('button', { name: 'Reindexar' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo completar la acción.')
    // El error no quita la selección.
    expect(screen.getByRole('checkbox', { name: 'Seleccionar «a.md»' })).toBeChecked()

    await userEvent.selectOptions(
      screen.getByRole('combobox', { name: 'Categoría' }),
      'Recursos humanos',
    )
    expect(screen.getByRole('checkbox', { name: 'Seleccionar «a.md»' })).not.toBeChecked()
    expect(screen.queryByRole('group', { name: /seleccionados/ })).toBeNull()

    // «Quitar selección».
    await userEvent.click(screen.getByRole('checkbox', { name: 'Seleccionar «a.md»' }))
    await userEvent.click(screen.getByRole('button', { name: 'Quitar selección' }))
    expect(screen.getByRole('checkbox', { name: 'Seleccionar «a.md»' })).not.toBeChecked()
    expect(screen.queryByRole('group', { name: /seleccionados/ })).toBeNull()
  })

  it('indica las páginas reconocidas por OCR y si quedaron incompletas (#142)', async () => {
    documentsApi([
      doc('1', 'escaneado.pdf', { kind: 'pdf', ocr_pages: 3, ocr_recognized: 3 }),
      doc('2', 'cartel.png', { kind: 'image', ocr_pages: 1, ocr_recognized: 1 }),
      doc('3', 'mixto.pdf', {
        kind: 'pdf',
        ocr_pages: 2,
        ocr_recognized: 1,
        ocr_error: 'No se pudo reconocer el texto de 1 página (pág. 4)',
        outdated: true,
      }),
      doc('4', 'normal.pdf', { kind: 'pdf', ocr_pages: 0, ocr_recognized: 0 }),
    ])
    renderApp('/admin/documents')

    const scanned = await screen.findByRole('row', { name: /escaneado\.pdf/ })
    expect(scanned).toHaveTextContent('Texto reconocido por OCR en 3 páginas')
    const image = screen.getByRole('row', { name: /cartel\.png/ })
    expect(image).toHaveTextContent('Imagen')
    expect(image).toHaveTextContent('Texto reconocido por OCR en 1 página')
    const mixed = screen.getByRole('row', { name: /mixto\.pdf/ })
    expect(mixed).toHaveTextContent(
      'OCR incompleto: No se pudo reconocer el texto de 1 página (pág. 4)',
    )
    expect(mixed).toHaveTextContent('Desactualizado')
    expect(screen.getByRole('row', { name: /normal\.pdf/ })).not.toHaveTextContent('OCR')
    // Se pueden elegir imágenes al subir.
    expect(screen.getByTestId('file-input')).toHaveAttribute(
      'accept',
      expect.stringContaining('.png'),
    )
  })

  it('muestra el resumen generado o por qué no se pudo generar (#64)', async () => {
    documentsApi([
      doc('1', 'a.md', { summary: 'Norma sobre el acceso a los sistemas.' }),
      doc('2', 'b.md', { summary_error: 'El modelo no responde' }),
    ])
    renderApp('/admin/documents')

    await userEvent.click(await screen.findByRole('button', { name: 'Editar: a.md' }))
    expect(screen.getByRole('form', { name: 'Editar «a.md»' })).toHaveTextContent(
      'Resumen generado: Norma sobre el acceso a los sistemas.',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Cancelar' }))
    await userEvent.click(screen.getByRole('button', { name: 'Editar: b.md' }))
    const form = screen.getByRole('form', { name: 'Editar «b.md»' })
    expect(form).toHaveTextContent('No se pudo generar el resumen: El modelo no responde')
    expect(form).not.toHaveTextContent('Resumen generado')
  })

  it('filtra los documentos por categoría', async () => {
    documentsApi(
      [
        doc('1', 'a.md', { category_id: 1 }),
        doc('2', 'b.md'),
        doc('3', 'c.md', { category_id: 2 }),
      ],
      {},
      [rrhh, calidad],
    )
    renderApp('/admin/documents')
    const filter = await screen.findByRole('combobox', { name: 'Categoría' })
    const names = () =>
      screen
        .getAllByRole('link', { name: /^Descargar / })
        .map((link) => link.getAttribute('aria-label')?.replace('Descargar ', ''))

    expect(names()).toEqual(['a.md', 'b.md', 'c.md'])
    await userEvent.selectOptions(filter, 'Recursos humanos')
    expect(names()).toEqual(['a.md'])
    await userEvent.selectOptions(filter, 'Sin categoría')
    expect(names()).toEqual(['b.md'])
  })

  it('crea, edita (nombre y otros nombres) y elimina categorías', async () => {
    const state = { categories: [rrhh] }
    const patched: unknown[] = []
    documentsApi([], {
      'GET /admin/categories': () => jsonResponse(state.categories),
      'POST /admin/categories': (init) => {
        const { name } = JSON.parse(init!.body as string) as { name: string }
        if (name === 'Recursos humanos') {
          return jsonResponse({ detail: 'Ya existe la categoría «Recursos humanos»' }, 409)
        }
        state.categories = [...state.categories, { id: 3, name, documents: 0 }]
        return jsonResponse(state.categories.at(-1), 201)
      },
      'PATCH /admin/categories/1': (init) => {
        const { name, aliases } = JSON.parse(init!.body as string)
        patched.push({ name, aliases })
        state.categories = state.categories.map((c) => (c.id === 1 ? { ...c, name, aliases } : c))
        return jsonResponse(state.categories[0])
      },
      'DELETE /admin/categories/3': () => {
        state.categories = state.categories.filter((c) => c.id !== 3)
        return jsonResponse(null, 204)
      },
    })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderApp('/admin/documents')
    const list = await screen.findByRole('list', { name: 'Categorías' })
    expect(list).toHaveTextContent('Recursos humanos1 documento')

    const name = screen.getByRole('textbox', { name: 'Nueva categoría' })
    await userEvent.type(name, 'Recursos humanos')
    await userEvent.click(screen.getByRole('button', { name: 'Añadir' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Ya existe la categoría «Recursos humanos»',
    )

    await userEvent.clear(name)
    await userEvent.type(name, 'Calidad{Enter}')
    await waitFor(() => expect(list).toHaveTextContent('Calidad'))
    expect(name).toHaveValue('')
    expect(screen.queryByRole('alert')).toBeNull()

    await userEvent.click(
      screen.getByRole('button', { name: 'Editar la categoría «Recursos humanos»' }),
    )
    const rename = screen.getByRole('textbox', {
      name: 'Nombre de la categoría «Recursos humanos»',
    })
    await userEvent.clear(rename)
    await userEvent.type(rename, 'Personas')
    await userEvent.type(
      screen.getByRole('textbox', { name: 'Otros nombres de la categoría «Recursos humanos»' }),
      ' RRHH, , RR. HH. {Enter}',
    )
    await waitFor(() => expect(list).toHaveTextContent('Personas(también: RRHH, RR. HH.)'))
    expect(patched).toEqual([{ name: 'Personas', aliases: ['RRHH', 'RR. HH.'] }])

    await userEvent.click(screen.getByRole('button', { name: 'Eliminar la categoría «Calidad»' }))
    await waitFor(() => expect(list).not.toHaveTextContent('Calidad'))
  })

  it('indica cuando no hay documentos y desactiva reindexar todo', async () => {
    documentsApi([])
    renderApp('/admin/documents')
    expect(await screen.findByText('Todavía no hay documentos.')).toBeVisible()
    expect(await screen.findByTestId('index-stats')).toHaveTextContent(
      '0 documentos · 0 fragmentos',
    )
    expect(screen.getByRole('button', { name: 'Reindexar todo' })).toBeDisabled()
  })

  it('sube ficheros y muestra el resultado de cada uno', async () => {
    const { state, api } = documentsApi([], {
      'POST /admin/documents': async (init) => {
        const sent = (init!.body as FormData).get('files') as File
        const results: Record<string, UploadResult> = {
          'nuevo.md': {
            filename: 'nuevo.md',
            document: doc('n', 'nuevo.md', { status: 'pending' }),
            duplicate: false,
            error: null,
          },
          'copia.md': {
            filename: 'copia.md',
            document: doc('n', 'nuevo.md'),
            duplicate: true,
            error: null,
          },
          'grande.pdf': {
            filename: 'grande.pdf',
            document: null,
            duplicate: false,
            error: 'Supera el tamaño máximo',
          },
        }
        const result = results[sent.name]
        if (!result) return jsonResponse({}, 500)
        if (result.document && !result.duplicate) state.docs = [result.document]
        return jsonResponse([result])
      },
    })
    renderApp('/admin/documents')
    const input = await screen.findByTestId('file-input')

    await userEvent.upload(
      input,
      [file('nuevo.md'), file('copia.md'), file('grande.pdf'), file('falla.html')],
      { applyAccept: false },
    )

    const uploads = await screen.findByRole('region', { name: 'Subidas' })
    await waitFor(() => expect(within(uploads).queryByText('Subiendo…')).toBeNull())
    expect(within(uploads).getByText('nuevo.md').nextSibling).toHaveTextContent('Subido')
    expect(within(uploads).getByText('copia.md').nextSibling).toHaveTextContent('Ya existía')
    expect(within(uploads).getByText('grande.pdf').nextSibling).toHaveTextContent(
      'Supera el tamaño máximo',
    )
    expect(within(uploads).getByText('falla.html').nextSibling).toHaveTextContent(
      'No se pudo subir',
    )
    expect(await screen.findByRole('row', { name: /nuevo\.md/ })).toHaveTextContent('Pendiente')
    expect(api.mock.calls.filter(([, i]) => i?.method === 'POST')).toHaveLength(4)
  })

  it('añade documentos por su dirección web', async () => {
    let body: unknown
    const page = 'https://intranet/gastos'
    const { state } = documentsApi(
      [],
      {
        'POST /admin/documents/urls': (init) => {
          body = JSON.parse(init!.body as string)
          state.docs = [
            doc('w', 'gastos.html', { title: 'Política de gastos', kind: 'web', source_url: page }),
          ]
          return jsonResponse([
            { filename: page, document: state.docs[0], duplicate: false, error: null },
            {
              filename: 'https://intranet/no',
              document: null,
              duplicate: false,
              error: 'No encontrado (404)',
            },
          ])
        },
      },
      [rrhh],
    )
    renderApp('/admin/documents')
    await screen.findAllByRole('option', { name: 'Recursos humanos' })
    await userEvent.selectOptions(
      screen.getByRole('combobox', { name: 'Categoría de los documentos que subas' }),
      'Recursos humanos',
    )
    const urls = screen.getByRole('textbox', { name: 'Direcciones web (una por línea)' })
    await userEvent.type(
      urls,
      ` ${page} {Enter}{Enter}https://intranet/no   Normativa  interna {Enter}${page} Otro`,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Añadir direcciones' }))

    const uploads = await screen.findByRole('region', { name: 'Subidas' })
    await waitFor(() =>
      expect(within(uploads).getByText(page).nextSibling).toHaveTextContent('Subido'),
    )
    expect(
      within(uploads).getByText('https://intranet/no · Normativa interna').nextSibling,
    ).toHaveTextContent('No encontrado (404)')
    // El título va tras la dirección; en las repetidas vale la primera línea (#141).
    expect(body).toEqual({
      urls: [
        { url: page, title: null },
        { url: 'https://intranet/no', title: 'Normativa interna' },
      ],
      use_filename: false,
      category_id: 1,
    })
    expect(urls).toHaveValue('')
    const row = await screen.findByRole('row', { name: /Política de gastos/ })
    expect(row).toHaveTextContent('Página web')
    const link = within(row).getByRole('link', { name: `Abrir ${page} (en otra pestaña)` })
    expect(link).toHaveAttribute('href', page)
    expect(link).toHaveAttribute('target', '_blank')
  })

  it('muestra la actualización de los documentos web y los comprueba a petición', async () => {
    const page = 'https://intranet/gastos'
    const web = (patch: Partial<DocumentItem> = {}) =>
      doc('w', 'gastos.html', {
        title: 'Política de gastos',
        kind: 'web',
        source_url: page,
        source_checked_at: '2026-11-25T10:00:00Z',
        source_changed_at: '2026-11-20T08:30:00Z',
        ...patch,
      })
    const { state, api } = documentsApi(
      [web({ source_error: 'No encontrado (404)', source_not_found: 2 }), doc('a', 'a.md')],
      {
        'POST /admin/documents/w/refresh': () => {
          state.docs = [web(), doc('a', 'a.md')]
          return jsonResponse(state.docs[0], 202)
        },
      },
    )
    renderApp('/admin/documents')

    const row = await screen.findByRole('row', { name: /Política de gastos/ })
    // En la zona horaria del navegador (la de los tests puede variar).
    const local = (iso: string) =>
      new Date(iso).toLocaleString('es-ES', { dateStyle: 'short', timeStyle: 'short' })
    expect(row).toHaveTextContent(
      `Comprobado: ${local('2026-11-25T10:00:00Z')} · Cambiado: ${local('2026-11-20T08:30:00Z')}`,
    )
    expect(row).toHaveTextContent('No encontrado en las 2 últimas comprobaciones')
    // Solo los documentos web se pueden comprobar.
    expect(screen.queryByRole('button', { name: 'Comprobar ahora: a.md' })).toBeNull()

    await userEvent.click(
      within(row).getByRole('button', { name: 'Comprobar ahora: Política de gastos' }),
    )

    await waitFor(() => expect(row).not.toHaveTextContent('No encontrado'))
    expect(api).toHaveBeenCalledWith(
      '/api/v1/admin/documents/w/refresh',
      expect.objectContaining({ method: 'POST' }),
    )
  })

  it('no envía más direcciones de las permitidas', async () => {
    const { api } = documentsApi([])
    renderApp('/admin/documents')
    const urls = await screen.findByRole('textbox', { name: 'Direcciones web (una por línea)' })

    fireEvent.change(urls, {
      target: { value: Array.from({ length: 51 }, (_, n) => `https://intranet/${n}`).join('\n') },
    })
    await userEvent.click(screen.getByRole('button', { name: 'Añadir direcciones' }))

    expect(screen.getByRole('alert')).toHaveTextContent('Como mucho 50 direcciones de una vez.')
    expect(api.mock.calls.some(([url]) => String(url).endsWith('/urls'))).toBe(false)
  })

  it('no envía un título demasiado largo (#141)', async () => {
    const { api } = documentsApi([])
    renderApp('/admin/documents')
    const urls = await screen.findByRole('textbox', { name: 'Direcciones web (una por línea)' })
    expect(urls).toHaveAccessibleDescription(/escríbelo en la misma línea, tras la dirección/)

    fireEvent.change(urls, {
      target: { value: `https://intranet/a Bien\nhttps://intranet/b ${'x'.repeat(256)}` },
    })
    await userEvent.click(screen.getByRole('button', { name: 'Añadir direcciones' }))

    expect(screen.getByRole('alert')).toHaveTextContent(
      'El título de https://intranet/b tiene más de 255 caracteres.',
    )
    expect(api.mock.calls.some(([url]) => String(url).endsWith('/urls'))).toBe(false)
  })

  it('sube un ZIP y muestra el resultado de cada fichero', async () => {
    documentsApi([], {
      'POST /admin/documents': () =>
        jsonResponse([
          {
            filename: 'guia.md',
            archive: 'lote.zip',
            document: doc('a', 'guia.md'),
            duplicate: false,
            error: null,
          },
          {
            filename: 'carpeta/copia.md',
            archive: 'lote.zip',
            document: doc('a', 'guia.md'),
            duplicate: true,
            error: null,
          },
          {
            filename: 'notas.txt',
            archive: 'lote.zip',
            document: null,
            duplicate: false,
            error: 'Tipo de fichero no admitido',
          },
        ]),
    })
    renderApp('/admin/documents')

    await userEvent.upload(await screen.findByTestId('file-input'), file('lote.zip', 'PK'))

    const uploads = await screen.findByRole('region', { name: 'Subidas' })
    await waitFor(() =>
      expect(within(uploads).getByText('lote.zip').nextSibling).toHaveTextContent(
        'ZIP: 2 ficheros subidos, 1 con errores',
      ),
    )
    const rows = within(uploads)
      .getAllByRole('listitem')
      .map((item) => item.textContent)
    expect(rows).toEqual([
      'lote.zipZIP: 2 ficheros subidos, 1 con errores',
      'lote.zip › guia.mdSubido',
      'lote.zip › carpeta/copia.mdYa existía',
      'lote.zip › notas.txtTipo de fichero no admitido',
    ])
  })

  it('pone cada fichero de un ZIP en la categoría de sus carpetas (#178)', async () => {
    const sent: FormData[] = []
    const entry = (filename: string, category: string | null, created = false) => ({
      filename,
      archive: 'lote.zip',
      document: doc(filename, filename),
      duplicate: false,
      error: null,
      category,
      category_created: created,
      archive_root: 'Documentos',
    })
    documentsApi([], {
      'POST /admin/documents': (init) => {
        sent.push(init!.body as FormData)
        return jsonResponse([
          entry('Documentos/raiz.md', null),
          entry('Documentos/Normativa/Becas/bases.md', 'Normativa - Becas', true),
          entry('Documentos/Normativa/Becas/plazos.md', 'Normativa - Becas'),
          entry('Documentos/RRHH/vacaciones.md', 'RRHH'),
        ])
      },
    })
    renderApp('/admin/documents')

    const folders = await screen.findByRole('checkbox', {
      name: 'En los ZIP, categoría según las carpetas',
    })
    expect(folders).toBeChecked()
    expect(folders).toHaveAccessibleDescription(/Normativa\/Becas → «Normativa - Becas»/)
    await userEvent.upload(screen.getByTestId('file-input'), file('lote.zip', 'PK'))

    const uploads = await screen.findByRole('region', { name: 'Subidas' })
    await waitFor(() => expect(within(uploads).getAllByRole('listitem')).toHaveLength(5))
    expect(sent[0].get('folder_categories')).toBe('true')
    expect(
      within(uploads)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual([
      'lote.zipZIP: 4 ficheros subidos' +
        'Todo el ZIP estaba dentro de la carpeta «Documentos»: no cuenta para las categorías.' +
        'Categoría nueva: Normativa - Becas.',
      'lote.zip › Documentos/raiz.mdSubido',
      'lote.zip › Documentos/Normativa/Becas/bases.mdSubido en «Normativa - Becas» (categoría nueva)',
      'lote.zip › Documentos/Normativa/Becas/plazos.mdSubido en «Normativa - Becas»',
      'lote.zip › Documentos/RRHH/vacaciones.mdSubido en «RRHH»',
    ])

    // Desmarcada, no se pide.
    await userEvent.click(folders)
    await userEvent.upload(screen.getByTestId('file-input'), file('otro.zip', 'PK'))
    await waitFor(() => expect(sent).toHaveLength(2))
    expect(sent[1].get('folder_categories')).toBeNull()
  })

  it('rechaza en el navegador los tipos no admitidos y acepta arrastrar y soltar', async () => {
    const { api } = documentsApi([], {
      'POST /admin/documents': () =>
        jsonResponse([
          { filename: 'a.md', document: doc('a', 'a.md'), duplicate: false, error: null },
        ]),
    })
    renderApp('/admin/documents')
    const zone = await screen.findByRole('region', { name: /Arrastra aquí/ })

    fireEvent.dragOver(zone)
    fireEvent.dragLeave(zone)
    fireEvent.drop(zone, { dataTransfer: { files: [file('hoja.xls'), file('a.md')] } })

    const uploads = await screen.findByRole('region', { name: 'Subidas' })
    expect(await within(uploads).findByText(/^Tipo de fichero no admitido/)).toBeVisible()
    await waitFor(() =>
      expect(within(uploads).getByText('a.md').nextSibling).toHaveTextContent('Subido'),
    )
    expect(api.mock.calls.filter(([, i]) => i?.method === 'POST')).toHaveLength(1)
  })

  it('consulta el estado mientras hay documentos en proceso', async () => {
    let calls = 0
    documentsApi([], {
      'GET /admin/documents': () => {
        calls++
        return jsonResponse([doc('1', 'a.md', { status: calls < 2 ? 'processing' : 'ready' })])
      },
    })
    renderApp('/admin/documents')

    expect(await screen.findByText('Procesando…')).toBeVisible()
    expect(await screen.findByText('Indexado', {}, { timeout: 4000 })).toBeVisible()
  })

  it('elimina tras confirmar y reindexa', async () => {
    const { state, api } = documentsApi([doc('1', 'a.md'), doc('2', 'b.md')], {
      'DELETE /admin/documents/1': () => {
        state.docs = state.docs.filter((d) => d.id !== '1')
        return jsonResponse(null, 204)
      },
      'POST /admin/documents/2/reindex': () =>
        jsonResponse(doc('2', 'b.md', { status: 'pending' })),
      'POST /admin/documents/reindex': () => jsonResponse({ scheduled: 1 }),
    })
    vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true)
    renderApp('/admin/documents')

    const remove = await screen.findByRole('button', { name: 'Eliminar: a.md' })
    await userEvent.click(remove)
    expect(screen.getByRole('row', { name: /a\.md/ })).toBeVisible()
    await userEvent.click(remove)
    await waitFor(() => expect(screen.queryByRole('row', { name: /a\.md/ })).toBeNull())

    await userEvent.click(screen.getByRole('button', { name: 'Reindexar: b.md' }))
    await userEvent.click(screen.getByRole('button', { name: 'Reindexar todo' }))
    await waitFor(() =>
      expect(api).toHaveBeenCalledWith('/api/v1/admin/documents/reindex', expect.anything()),
    )
    expect(api).toHaveBeenCalledWith('/api/v1/admin/documents/2/reindex', expect.anything())
  })

  it('muestra errores de carga y de acciones', async () => {
    documentsApi([doc('1', 'a.md')], {
      'DELETE /admin/documents/1': () => jsonResponse({}, 500),
    })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderApp('/admin/documents')
    await userEvent.click(await screen.findByRole('button', { name: 'Eliminar: a.md' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('No se pudo completar la acción.')
  })

  it('muestra error si no se pueden cargar los documentos', async () => {
    documentsApi([], { 'GET /admin/documents': () => jsonResponse({}, 500) })
    renderApp('/admin/documents')
    expect(
      await screen.findByText('No se pudieron cargar los documentos.', {}, { timeout: 4000 }),
    ).toBeVisible()
  })

  it('se accede desde la navegación de administración', async () => {
    documentsApi([], {
      'GET /admin/prompt': () =>
        jsonResponse({ content: 'x', version_id: null, updated_at: null, is_default: true }),
      'GET /admin/prompt/versions': () => jsonResponse([]),
    })
    renderApp('/admin/prompt')
    await userEvent.click(await screen.findByRole('link', { name: 'Documentos' }))
    expect(await screen.findByRole('heading', { name: 'Documentos' })).toBeVisible()
  })
})

describe('Orígenes sincronizados (#179)', () => {
  const source = (patch: Partial<DocumentSource> = {}): DocumentSource => ({
    id: 7,
    name: 'Normativa',
    kind: 'smb',
    location: '\\\\servidor\\docs\\normativa',
    username: 'DOM\\lector',
    password_set: true,
    recursive: true,
    category_mode: 'folders',
    category_id: null,
    use_filename: false,
    enabled: true,
    interval_hours: 24,
    syncing: false,
    last_sync_at: '2026-12-21T10:00:00Z',
    last_error: null,
    last_stats: {
      files: 12,
      added: 2,
      updated: 1,
      moved: 0,
      missing: 1,
      removed: 0,
      duplicates: 0,
      unsupported: 3,
      errors: [{ path: 'grande.pdf', error: 'Supera el tamaño máximo de subida (50 MB)' }],
    },
    documents: 11,
    created_by: 'admin',
    created_at: '2026-12-20T10:00:00Z',
    ...patch,
  })

  it('muestra cada origen con su última revisión y lo revisa ahora', async () => {
    let current = source()
    const synced: string[] = []
    documentsApi([doc('a', 'bases.md', { origin_id: 7, origin_path: 'Becas/bases.md' })], {
      'GET /admin/sources': () => jsonResponse([current]),
      'POST /admin/sources/7/sync': (_init, url) => {
        synced.push(url)
        current = { ...current, syncing: true }
        return jsonResponse({ queued: true }, 202)
      },
    })
    renderApp('/admin/documents')

    const sources = await screen.findByRole('region', { name: 'Orígenes sincronizados' })
    const [item] = await within(sources).findAllByRole('listitem')
    expect(item).toHaveTextContent(
      'Normativa · Carpeta compartida (SMB) · \\\\servidor\\docs\\normativa · 11 documentos',
    )
    expect(item).toHaveTextContent(
      /Revisado el .*: 12 ficheros, 2 nuevos, 1 cambiado, 1 sin encontrar\./,
    )
    expect(within(item).getByText('1 fichero no se ha podido añadir:')).toBeVisible()
    expect(item).toHaveTextContent('grande.pdf: Supera el tamaño máximo de subida (50 MB)')
    expect(await screen.findByText('Origen «Normativa»: Becas/bases.md')).toBeVisible()

    await userEvent.click(within(item).getByRole('button', { name: 'Revisar ahora' }))
    expect(await within(item).findByRole('button', { name: 'Revisando…' })).toBeDisabled()
    expect(synced).toHaveLength(1)
  })

  it('añade un origen tras probar la conexión', async () => {
    const created: unknown[] = []
    const tested: unknown[] = []
    let list: DocumentSource[] = []
    documentsApi(
      [],
      {
        'GET /admin/sources': () => jsonResponse(list),
        'POST /admin/sources/test': (init) => {
          tested.push(JSON.parse(init!.body as string))
          return jsonResponse({
            ok: true,
            detail: 'Conectado: 25 ficheros.',
            files: ['a.pdf', 'Becas/b.pdf'],
            total: 25,
          })
        },
        'POST /admin/sources': (init) => {
          created.push(JSON.parse(init!.body as string))
          list = [source({ name: 'Becas', documents: 0, last_sync_at: null, last_stats: null })]
          return jsonResponse(list[0], 201)
        },
      },
      [rrhh],
    )
    renderApp('/admin/documents')

    const sources = await screen.findByRole('region', { name: 'Orígenes sincronizados' })
    expect(within(sources).getByText('Todavía no hay orígenes.')).toBeVisible()
    await userEvent.click(within(sources).getByRole('button', { name: 'Añadir un origen' }))
    const form = within(sources).getByRole('form', { name: 'Añadir un origen' })
    await userEvent.type(within(form).getByLabelText('Nombre'), 'Becas')
    const location = within(form).getByLabelText('Carpeta')
    expect(location).toHaveAccessibleDescription(/\\\\servidor\\documentos\\normativa/)
    await userEvent.type(location, '//servidor/docs/becas')
    await userEvent.type(within(form).getByLabelText('Usuario'), 'lector')
    await userEvent.type(within(form).getByLabelText('Contraseña'), 'clave')
    await userEvent.selectOptions(
      within(form).getByLabelText('Categoría de los ficheros sueltos'),
      'Recursos humanos',
    )
    await userEvent.click(within(form).getByRole('button', { name: 'Probar conexión' }))

    const status = await within(form).findByRole('status')
    expect(status).toHaveTextContent('Conectado: 25 ficheros.a.pdfBecas/b.pdf… y 23 más.')
    expect(tested[0]).toMatchObject({ location: '//servidor/docs/becas', password: 'clave' })

    // Una categoría fija obliga a elegirla.
    await userEvent.selectOptions(
      within(form).getByLabelText('Categoría de los documentos'),
      'Una categoría para todos',
    )
    await userEvent.selectOptions(within(form).getByLabelText('Categoría'), 'Sin categoría')
    expect(within(form).getByRole('button', { name: 'Guardar' })).toBeDisabled()
    await userEvent.selectOptions(within(form).getByLabelText('Categoría'), 'Recursos humanos')
    await userEvent.click(within(form).getByRole('button', { name: 'Guardar' }))

    await waitFor(() => expect(created).toHaveLength(1))
    expect(created[0]).toMatchObject({
      name: 'Becas',
      kind: 'smb',
      username: 'lector',
      password: 'clave',
      category_mode: 'fixed',
      category_id: 1,
      interval_hours: 24,
    })
    expect(await within(sources).findByText(/Todavía no se ha revisado/)).toBeVisible()
  })

  it('cada tipo de origen tiene su ayuda y pide credenciales si hacen falta (#180)', async () => {
    documentsApi([], { 'GET /admin/sources': () => jsonResponse([]) }, [rrhh])
    renderApp('/admin/documents')

    const sources = await screen.findByRole('region', { name: 'Orígenes sincronizados' })
    await userEvent.click(within(sources).getByRole('button', { name: 'Añadir un origen' }))
    const form = within(sources).getByRole('form', { name: 'Añadir un origen' })
    const kind = within(form).getByLabelText('Tipo')

    await userEvent.selectOptions(kind, 'WebDAV (Nextcloud, SharePoint local…)')
    expect(within(form).getByLabelText('Carpeta')).toHaveAccessibleDescription(
      /remote\.php\/dav\/files/,
    )
    expect(within(form).getByLabelText('Usuario')).toBeVisible()
    expect(within(form).getByLabelText('Contraseña')).toBeVisible()

    await userEvent.selectOptions(kind, 'Carpeta del servidor')
    expect(within(form).getByLabelText('Carpeta')).toHaveAccessibleDescription(
      /CHATBOT_SOURCES_LOCAL_ROOT/,
    )
    expect(within(form).queryByLabelText('Usuario')).toBeNull()
  })

  it('al eliminar un origen pregunta si se borran sus documentos', async () => {
    const deleted: string[] = []
    documentsApi([], {
      'GET /admin/sources': () => jsonResponse(deleted.length ? [] : [source()]),
      'DELETE /admin/sources/7*': (_init, url) => {
        deleted.push(url)
        return new Response(null, { status: 204 })
      },
    })
    renderApp('/admin/documents')

    const sources = await screen.findByRole('region', { name: 'Orígenes sincronizados' })
    await userEvent.click(await within(sources).findByRole('button', { name: 'Eliminar' }))
    const confirm = within(sources).getByRole('group', {
      name: '¿Eliminar el origen «Normativa»? Tiene 11 documentos.',
    })
    await userEvent.click(
      within(confirm).getByRole('button', { name: 'Eliminar también sus documentos' }),
    )

    await waitFor(() => expect(deleted).toHaveLength(1))
    expect(deleted[0]).toContain('delete_documents=true')
    expect(await within(sources).findByText('Todavía no hay orígenes.')).toBeVisible()
  })

  it('edita un origen conservando la contraseña guardada', async () => {
    const updated: unknown[] = []
    documentsApi([], {
      'GET /admin/sources': () => jsonResponse([source()]),
      'PATCH /admin/sources/7': (init) => {
        updated.push(JSON.parse(init!.body as string))
        return jsonResponse(source({ interval_hours: 6 }))
      },
    })
    renderApp('/admin/documents')

    const sources = await screen.findByRole('region', { name: 'Orígenes sincronizados' })
    await userEvent.click(
      await within(sources).findByRole('button', { name: 'Editar «Normativa»' }),
    )
    const form = within(sources).getByRole('form', { name: 'Editar «Normativa»' })
    expect(within(form).getByLabelText('Contraseña')).toHaveAccessibleDescription(
      'Hay una contraseña guardada: déjalo vacío para conservarla.',
    )
    const interval = within(form).getByLabelText('Revisar cada (horas)')
    await userEvent.clear(interval)
    await userEvent.type(interval, '6')
    await userEvent.click(within(form).getByRole('button', { name: 'Guardar' }))

    await waitFor(() => expect(updated).toHaveLength(1))
    expect(updated[0]).toMatchObject({ interval_hours: 6, password: '' })
  })
})
