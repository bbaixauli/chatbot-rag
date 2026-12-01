/**
 * Markdown de las respuestas convertido en nodos DOM, sin `innerHTML`: el widget vive en una
 * web ajena y el texto lo genera un modelo, así que nunca se interpreta como HTML.
 *
 * Admite lo que suelen usar los modelos: párrafos, encabezados, listas (un nivel), bloques
 * de código, tablas sencillas (GFM), negrita, cursiva, código en línea, enlaces http(s) y
 * las citas `[n]`, que enlazan a la fuente.
 */

/** Devuelve el enlace de la cita `n`, o `null` si no hay fuente con ese número. */
export type CitationLink = (n: number) => { href: string; title: string } | null

const SAFE_PROTOCOLS = new Set(['http:', 'https:'])

/** URL absoluta http(s), o `null` si no lo es (javascript:, data:…). */
export function safeUrl(href: string): string | null {
  try {
    const url = new URL(href)
    return SAFE_PROTOCOLS.has(url.protocol) ? url.href : null
  } catch {
    return null
  }
}

export function externalLink(href: string, text: string, title?: string): HTMLAnchorElement {
  const a = document.createElement('a')
  a.href = href
  a.target = '_blank'
  a.rel = 'noopener noreferrer'
  a.textContent = text
  if (title) a.title = title
  return a
}

// Por orden: código, enlace, cita, negrita, cursiva.
const INLINE =
  /(`+)([^`]+?)\1|\[([^\]\n]+)\]\(([^)\s]+)(?:\s+"([^"]*)")?\)|\[(\d+)\]|\*\*(.+?)\*\*|__(.+?)__|\*([^*\s][^*]*?)\*|_([^_\s][^_]*?)_/g

/** Contenido en línea de un bloque. */
export function renderInline(text: string, cite: CitationLink): Node[] {
  const nodes: Node[] = []
  let last = 0
  const pushText = (value: string) => {
    if (value) nodes.push(document.createTextNode(value))
  }
  for (const m of text.matchAll(INLINE)) {
    const index = m.index ?? 0
    pushText(text.slice(last, index))
    last = index + m[0].length
    if (m[2] !== undefined) {
      const code = document.createElement('code')
      code.textContent = m[2]
      nodes.push(code)
    } else if (m[3] !== undefined) {
      const href = safeUrl(m[4])
      nodes.push(href ? externalLink(href, m[3], m[5]) : document.createTextNode(m[3]))
    } else if (m[6] !== undefined) {
      const link = cite(Number(m[6]))
      if (link) {
        const a = externalLink(link.href, `[${m[6]}]`, link.title)
        a.className = 'cita'
        nodes.push(a)
      } else {
        pushText(m[0])
      }
    } else if (m[7] !== undefined || m[8] !== undefined) {
      const strong = document.createElement('strong')
      strong.append(...renderInline(m[7] ?? m[8], cite))
      nodes.push(strong)
    } else {
      const em = document.createElement('em')
      em.append(...renderInline(m[9] ?? m[10], cite))
      nodes.push(em)
    }
  }
  pushText(text.slice(last))
  return nodes
}

const HEADING = /^(#{1,6})\s+(.*)$/
const BULLET = /^\s*[-*+]\s+(.*)$/
const ORDERED = /^\s*(\d+)[.)]\s+(.*)$/
const FENCE = /^\s*(```|~~~)/
const TABLE_ROW = /^\s*\|.*\|\s*$/
const TABLE_SEPARATOR = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/

function cells(row: string): string[] {
  return row
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .split('|')
    .map((c) => c.trim())
}

function element<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  children: Node[] = [],
): HTMLElementTagNameMap[K] {
  const el = document.createElement(tag)
  el.append(...children)
  return el
}

/** Convierte el Markdown en un fragmento de nodos DOM. */
export function renderMarkdown(
  markdown: string,
  cite: CitationLink = () => null,
): DocumentFragment {
  const fragment = document.createDocumentFragment()
  const lines = markdown.replaceAll('\r\n', '\n').split('\n')
  let i = 0
  const inline = (text: string) => renderInline(text, cite)

  while (i < lines.length) {
    const line = lines[i]
    if (!line.trim()) {
      i++
      continue
    }
    if (FENCE.test(line)) {
      const fence = line.trim().slice(0, 3)
      const code: string[] = []
      i++
      while (i < lines.length && !lines[i].trim().startsWith(fence)) code.push(lines[i++])
      i++ // cierre (o fin del texto, si el modelo no lo cerró)
      const pre = element('pre', [element('code', [document.createTextNode(code.join('\n'))])])
      fragment.append(pre)
      continue
    }
    const heading = HEADING.exec(line)
    if (heading) {
      // Dentro del widget los encabezados no forman parte del esquema de la página.
      const p = element('p', [element('strong', inline(heading[2]))])
      p.className = 'encabezado'
      fragment.append(p)
      i++
      continue
    }
    if (TABLE_ROW.test(line) && i + 1 < lines.length && TABLE_SEPARATOR.test(lines[i + 1])) {
      const head = element(
        'tr',
        cells(line).map((c) => element('th', inline(c))),
      )
      const rows: HTMLTableRowElement[] = []
      i += 2
      while (i < lines.length && TABLE_ROW.test(lines[i])) {
        rows.push(
          element(
            'tr',
            cells(lines[i++]).map((c) => element('td', inline(c))),
          ),
        )
      }
      const table = element('table', [element('thead', [head]), element('tbody', rows)])
      const wrapper = element('div', [table])
      wrapper.className = 'tabla'
      fragment.append(wrapper)
      continue
    }
    const listKind = BULLET.test(line) ? 'ul' : ORDERED.test(line) ? 'ol' : null
    if (listKind) {
      const pattern = listKind === 'ul' ? BULLET : ORDERED
      const list = document.createElement(listKind)
      const first = ORDERED.exec(line)
      if (list instanceof HTMLOListElement && first && first[1] !== '1') {
        list.start = Number(first[1])
      }
      while (i < lines.length && pattern.test(lines[i])) {
        const match = pattern.exec(lines[i++]) as RegExpExecArray
        list.append(element('li', inline(match[match.length - 1])))
      }
      fragment.append(list)
      continue
    }
    // Párrafo: líneas seguidas hasta una vacía o el comienzo de otro bloque.
    const paragraph: string[] = [line]
    i++
    while (
      i < lines.length &&
      lines[i].trim() &&
      !FENCE.test(lines[i]) &&
      !HEADING.test(lines[i]) &&
      !BULLET.test(lines[i]) &&
      !ORDERED.test(lines[i]) &&
      !TABLE_ROW.test(lines[i])
    ) {
      paragraph.push(lines[i++])
    }
    const p = document.createElement('p')
    paragraph.forEach((text, index) => {
      if (index > 0) p.append(document.createElement('br'))
      p.append(...inline(text.trim()))
    })
    fragment.append(p)
  }
  return fragment
}
