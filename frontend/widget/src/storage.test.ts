import { afterEach, describe, expect, it, vi } from 'vitest'
import { StateStore, emptyState } from './storage'

afterEach(() => sessionStorage.clear())

describe('StateStore', () => {
  it('guarda y recupera el estado de cada chatbot por separado', () => {
    const store = new StateStore('https://a')
    const state = { ...emptyState(), conversationId: 'c1', open: true }
    store.save(state)
    expect(store.load()).toEqual(state)
    expect(new StateStore('https://b').load()).toEqual(emptyState())
    // Dos chatbots de la misma aplicación (#130).
    expect(new StateStore('https://a', 'rrhh').load()).toEqual(emptyState())
  })

  it('conserva solo los últimos mensajes', () => {
    const store = new StateStore('https://a')
    const messages = Array.from({ length: 70 }, (_, i) => ({
      role: 'user' as const,
      content: `${i}`,
    }))
    store.save({ ...emptyState(), messages })
    const loaded = store.load().messages
    expect(loaded).toHaveLength(60)
    expect(loaded[0].content).toBe('10')
  })

  it('un valor corrupto o un almacenamiento bloqueado no rompen el widget', () => {
    sessionStorage.setItem('chatbot-widget:https://a', '{no es json')
    expect(new StateStore('https://a').load()).toEqual(emptyState())

    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('lleno', 'QuotaExceededError')
    })
    expect(() => new StateStore('https://a').save(emptyState())).not.toThrow()
    const blocked = vi.spyOn(window, 'sessionStorage', 'get').mockImplementation(() => {
      throw new DOMException('bloqueado', 'SecurityError')
    })
    expect(new StateStore('https://a').load()).toEqual(emptyState())
    blocked.mockRestore()
  })
})
