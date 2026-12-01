import { describe, expect, it } from 'vitest'
import { renderMarkdown, safeUrl } from './markdown'

function html(markdown: string, cite?: Parameters<typeof renderMarkdown>[1]): string {
  const div = document.createElement('div')
  div.append(renderMarkdown(markdown, cite))
  return div.innerHTML
}

describe('renderMarkdown', () => {
  it('nunca interpreta HTML', () => {
    const out = html('<script>alert(1)</script>\n\n<img src=x onerror="alert(1)">')
    expect(out).toBe(
      '<p>&lt;script&gt;alert(1)&lt;/script&gt;</p><p>&lt;img src=x onerror="alert(1)"&gt;</p>',
    )
  })

  it('párrafos con saltos de línea, negrita, cursiva y código', () => {
    expect(html('Hola **mundo** y _todos_\n`x = 1` y *más*')).toBe(
      '<p>Hola <strong>mundo</strong> y <em>todos</em><br><code>x = 1</code> y <em>más</em></p>',
    )
  })

  it('encabezados como texto destacado (no alteran el esquema de la web)', () => {
    expect(html('## Plazos')).toBe('<p class="encabezado"><strong>Plazos</strong></p>')
  })

  it('listas, también numeradas desde otro número', () => {
    expect(html('- uno\n- **dos**\n\n3. tres\n4. cuatro')).toBe(
      '<ul><li>uno</li><li><strong>dos</strong></li></ul><ol start="3"><li>tres</li><li>cuatro</li></ol>',
    )
  })

  it('bloques de código, aunque el modelo no los cierre', () => {
    expect(html('```python\nprint("<b>")\n```\nfin')).toBe(
      '<pre><code>print("&lt;b&gt;")</code></pre><p>fin</p>',
    )
    expect(html('```\nsin cerrar')).toBe('<pre><code>sin cerrar</code></pre>')
  })

  it('una línea de guiones tras un párrafo no es una tabla', () => {
    expect(html('Texto\n---')).toBe('<p>Texto<br>---</p>')
  })

  it('tablas sencillas', () => {
    expect(html('| Tipo | Días |\n|---|:-:|\n| Vacaciones | 23 |')).toBe(
      '<div class="tabla"><table><thead><tr><th>Tipo</th><th>Días</th></tr></thead>' +
        '<tbody><tr><td>Vacaciones</td><td>23</td></tr></tbody></table></div>',
    )
  })

  it('solo enlaces http(s), que se abren en una pestaña nueva', () => {
    expect(html('[web](https://ejemplo.es "Título") y [mal](javascript:void)')).toBe(
      '<p><a href="https://ejemplo.es/" target="_blank" rel="noopener noreferrer" ' +
        'title="Título">web</a> y mal</p>',
    )
  })

  it('las citas enlazan a su fuente; las desconocidas quedan como texto', () => {
    const cite = (n: number) => (n === 1 ? { href: 'https://chat/doc', title: 'Guía' } : null)
    expect(html('Son 23 días [1][2].', cite)).toBe(
      '<p>Son 23 días <a href="https://chat/doc" target="_blank" rel="noopener noreferrer" ' +
        'title="Guía" class="cita">[1]</a>[2].</p>',
    )
  })
})

describe('safeUrl', () => {
  it.each([
    ['https://ejemplo.es/a', 'https://ejemplo.es/a'],
    ['http://ejemplo.es', 'http://ejemplo.es/'],
    ['javascript:alert(1)', null],
    ['data:text/html,x', null],
    ['/relativa', null],
  ])('%s', (href, expected) => {
    expect(safeUrl(href)).toBe(expected)
  })
})
