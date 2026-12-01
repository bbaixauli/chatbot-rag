/**
 * Lector de Server-Sent Events sobre `fetch` (EventSource no admite POST ni cabeceras).
 * Sin dependencias: lo usan la SPA y el widget para otras webs (#31).
 */

export interface RawEvent {
  event: string
  data: string
}

/** Lee un flujo Server-Sent Events y devuelve cada evento completo. */
export async function* readSSE(stream: ReadableStream<Uint8Array>): AsyncGenerator<RawEvent> {
  const reader = stream.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    buffer += decoder.decode(value, { stream: !done }).replaceAll('\r\n', '\n')
    let boundary = buffer.indexOf('\n\n')
    while (boundary !== -1) {
      const parsed = parseBlock(buffer.slice(0, boundary))
      buffer = buffer.slice(boundary + 2)
      if (parsed) yield parsed
      boundary = buffer.indexOf('\n\n')
    }
    if (done) break
  }
  const tail = parseBlock(buffer)
  if (tail) yield tail
}

function parseBlock(block: string): RawEvent | null {
  let event = 'message'
  const data: string[] = []
  for (const line of block.split('\n')) {
    if (line.startsWith('event:')) event = line.slice(6).trim()
    else if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''))
  }
  return data.length ? { event, data: data.join('\n') } : null
}
