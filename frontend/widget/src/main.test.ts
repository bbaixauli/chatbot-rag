import { afterEach, describe, expect, it, vi } from 'vitest'
import { BASE, config, json, mockFetch } from '../test/helpers'
import { chatbotBase, start, stop } from './main'

afterEach(() => {
  document.body.replaceChildren()
  delete window.__chatbotWidget
})

describe('chatbotBase', () => {
  it.each([
    ['https://chat.org/widget/chatbot.js', 'https://chat.org'],
    ['https://org.es/chatbot/widget/chatbot.js?v=2', 'https://org.es/chatbot'],
    ['https://chat.org/otro.js', null],
    ['no es una url', null],
  ])('%s', (src, expected) => {
    expect(chatbotBase(src)).toBe(expected)
  })
})

describe('start', () => {
  it('muestra el widget una sola vez aunque se incluya dos veces', async () => {
    mockFetch({ 'GET /config': () => json(config()) })
    const widget = await start(BASE)
    expect(widget).not.toBeNull()
    expect(document.querySelectorAll('[data-chatbot-widget]')).toHaveLength(1)
    expect(await start(BASE)).toBeNull()
    expect(document.querySelectorAll('[data-chatbot-widget]')).toHaveLength(1)
  })

  it('no muestra nada si el widget no está disponible para esta web', async () => {
    mockFetch({ 'GET /config': () => json({ detail: 'No' }, 403) })
    const info = vi.spyOn(console, 'info').mockImplementation(() => {})
    expect(await start(BASE)).toBeNull()
    expect(document.querySelector('[data-chatbot-widget]')).toBeNull()
    expect(info).toHaveBeenCalled()
    expect(window.__chatbotWidget).toBeUndefined()
  })
})

describe('stop', () => {
  it('quita el widget y permite volver a mostrarlo', async () => {
    mockFetch({ 'GET /config': () => json(config()) })
    await start(BASE)
    stop()
    expect(document.querySelector('[data-chatbot-widget]')).toBeNull()
    expect(window.__chatbotWidget).toBeUndefined()
    expect(await start(BASE)).not.toBeNull()
  })
})

describe('stop durante la carga', () => {
  it('no muestra el widget si se quita antes de tener la configuración', async () => {
    mockFetch({ 'GET /config': () => json(config()) })
    const pending = start(BASE)
    stop()
    expect(await pending).toBeNull()
    expect(document.querySelector('[data-chatbot-widget]')).toBeNull()
  })
})
