import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { Source } from '../api/client'
import { linkCitations, sourceLabel } from '../utils/citations'
import { MessageBubble } from './MessageBubble'

const source = (number: number, patch: Partial<Source> = {}): Source => ({
  number,
  document_id: `d${number}`,
  filename: 'manual.pdf',
  page: null,
  heading: null,
  snippet: 'Fragmento de ejemplo',
  cited: true,
  ...patch,
})

function renderBubble(content: string, sources: Source[]) {
  render(
    <ul>
      <MessageBubble role="assistant" content={content} sources={sources} />
    </ul>,
  )
}

describe('sourceLabel', () => {
  it('muestra página, sección o solo el fichero', () => {
    expect(sourceLabel(source(1, { page: 3 }))).toBe('manual.pdf · pág. 3')
    // Apartado de un PDF (#74): el último encabezado.
    expect(sourceLabel(source(1, { page: 4, heading: '3 Accesos > 3.2 Bajas' }))).toBe(
      'manual.pdf · pág. 4 — 3.2 Bajas',
    )
    expect(sourceLabel(source(1, { heading: 'A > B' }))).toBe('manual.pdf — A > B')
    expect(sourceLabel(source(1))).toBe('manual.pdf')
  })

  it('usa el título del documento y no repite la sección si es el título', () => {
    const titled = { title: 'Manual del empleado' }
    expect(sourceLabel(source(1, { ...titled, page: 3 }))).toBe('Manual del empleado · pág. 3')
    expect(sourceLabel(source(1, { ...titled, heading: 'Altas' }))).toBe(
      'Manual del empleado — Altas',
    )
    expect(sourceLabel(source(1, { ...titled, heading: 'Manual del empleado' }))).toBe(
      'Manual del empleado',
    )
  })
})

describe('fuentes de Office y OpenDocument', () => {
  it('las presentaciones citan diapositivas', () => {
    expect(sourceLabel(source(1, { filename: 'plan.pptx', page: 2 }))).toBe('plan.pptx · diap. 2')
    expect(sourceLabel(source(1, { filename: 'plan.odp', page: 3 }))).toBe('plan.odp · diap. 3')
  })

  it('solo los PDF se enlazan a la página', () => {
    const [pdf, slides] = [
      source(1, { page: 2 }),
      source(2, { filename: 'plan.pptx', page: 2, document_id: 'd2' }),
    ]
    expect(linkCitations('[1][2]', [pdf, slides])).toBe(
      '[\\[1\\]](/api/v1/documents/d1/file#page=2 "manual.pdf · pág. 2")' +
        '[\\[2\\]](/api/v1/documents/d2/file "plan.pptx · diap. 2")',
    )
  })
})

describe('fuentes de documentos web', () => {
  it('enlazan a la dirección original (los PDF, en la página citada)', () => {
    const page = source(1, { filename: 'gastos.html', url: 'https://intranet/gastos' })
    const pdf = source(2, { page: 3, url: 'https://intranet/manual.pdf', document_id: 'd2' })
    expect(linkCitations('[1][2]', [page, pdf])).toBe(
      '[\\[1\\]](https://intranet/gastos "gastos.html")' +
        '[\\[2\\]](https://intranet/manual.pdf#page=3 "manual.pdf · pág. 3")',
    )
  })
})

describe('linkCitations', () => {
  it('enlaza solo las citas con documento disponible', () => {
    const sources = [source(1, { page: 2 }), source(2, { document_id: null })]
    expect(linkCitations('A [1], B [2], C [3] y [enlace](x).', sources)).toBe(
      'A [\\[1\\]](/api/v1/documents/d1/file#page=2 "manual.pdf · pág. 2"), B [2], C [3] y [enlace](x).',
    )
    expect(linkCitations('Sin fuentes [1]', [])).toBe('Sin fuentes [1]')
  })

  it('escapa comillas del título', () => {
    expect(linkCitations('[1]', [source(1, { filename: 'a"b.md' })])).toContain('"a\'b.md"')
  })
})

describe('MessageBubble con fuentes', () => {
  it('muestra las fuentes citadas con enlace al documento y la página', () => {
    renderBubble('Hay 23 días [1].', [
      source(1, { page: 4 }),
      source(2, { filename: 'guia.md', heading: 'Vacaciones' }),
    ])

    const list = screen.getByRole('region', { name: 'Fuentes' })
    const pdf = within(list).getByRole('link', { name: 'Abrir fuente: [1] manual.pdf · pág. 4' })
    expect(pdf).toHaveAttribute('href', '/api/v1/documents/d1/file#page=4')
    expect(pdf).toHaveAttribute('target', '_blank')
    expect(pdf).toHaveAttribute('rel', 'noopener noreferrer')
    expect(pdf).toHaveAttribute('title', 'Fragmento de ejemplo')
    expect(
      within(list).getByRole('link', { name: 'Abrir fuente: [2] guia.md — Vacaciones' }),
    ).toHaveAttribute('href', '/api/v1/documents/d2/file')

    const inline = screen.getByRole('link', { name: '[1]' })
    expect(inline).toHaveAttribute('href', '/api/v1/documents/d1/file#page=4')
    expect(inline).toHaveAttribute('target', '_blank')
  })

  it('titula «Fuentes consultadas» si el modelo no citó', () => {
    renderBubble('Respuesta sin citas.', [source(1, { cited: false })])
    expect(screen.getByRole('region', { name: 'Fuentes consultadas' })).toBeVisible()
  })

  it('muestra las fuentes de documentos eliminados sin enlace', () => {
    renderBubble('Texto [1].', [source(1, { document_id: null })])

    const list = screen.getByRole('region', { name: 'Fuentes' })
    expect(within(list).queryByRole('link')).toBeNull()
    expect(list).toHaveTextContent('[1] manual.pdf (documento eliminado)')
    expect(screen.queryByRole('link', { name: '[1]' })).toBeNull()
  })

  it('no muestra sección de fuentes sin fuentes ni en mensajes del usuario', () => {
    renderBubble('Hola', [])
    render(
      <ul>
        <MessageBubble role="user" content="Pregunta" sources={[source(1)]} />
      </ul>,
    )
    expect(screen.queryByRole('region')).toBeNull()
  })

  it('avisa antes de la respuesta si no se pudo consultar la documentación', () => {
    render(
      <ul>
        <MessageBubble role="assistant" content="Respuesta sin documentos" retrievalFailed />
        <MessageBubble role="assistant" content="Respuesta normal" />
      </ul>,
    )
    const notes = screen.getAllByRole('note')
    expect(notes).toHaveLength(1)
    expect(notes[0]).toHaveTextContent('No se ha podido consultar la documentación')
    // El aviso va antes del texto de la respuesta.
    const answer = screen.getByText('Respuesta sin documentos')
    expect(notes[0].compareDocumentPosition(answer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('indica las categorías y los documentos en los que se buscó', () => {
    render(
      <ul>
        <MessageBubble
          role="assistant"
          content="Respuesta"
          sources={[]}
          scope={{
            documents: [{ id: 'd1', filename: 'nor13.pdf', title: 'NOR-013' }],
            categories: [{ id: 1, name: 'Recursos humanos' }],
            source: 'selector',
          }}
        />
        <MessageBubble
          role="assistant"
          content="Otra"
          sources={[]}
          scope={{ documents: [], categories: [], source: 'selector' }}
        />
      </ul>,
    )
    expect(screen.getAllByText(/Buscado solo en/)).toHaveLength(1)
    expect(screen.getByText(/Buscado solo en/)).toHaveTextContent(
      'Buscado solo en: Recursos humanos, NOR-013',
    )
  })

  it('indica la categoría nombrada en la pregunta (#94)', () => {
    render(
      <ul>
        <MessageBubble
          role="assistant"
          content="Respuesta"
          sources={[]}
          scope={{
            documents: [],
            categories: [{ id: 1, name: 'Recursos humanos' }],
            source: 'detected',
          }}
        />
      </ul>,
    )
    expect(screen.getByText(/Buscado solo en/)).toHaveTextContent(
      'Buscado solo en: Recursos humanos (nombrado en la pregunta)',
    )
  })
})
