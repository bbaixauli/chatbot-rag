import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { health, jsonResponse, mockApi, renderApp, sseResponse } from '../test/utils'

const chatbot = (slug: string) => ({ slug, title: `Chatbot ${slug}`, description: `Sobre ${slug}` })
const conversation = (id: string, title: string) => ({
  id,
  title,
  created_at: '',
  updated_at: '',
})

function api(slugs: string[], overrides: Parameters<typeof mockApi>[0] = {}) {
  return mockApi({
    'GET /health': health,
    'GET /auth/session': () => jsonResponse({ mode: 'none', authenticated: false, user: null }),
    'GET /chatbots': () => jsonResponse(slugs.map(chatbot)),
    'GET /conversations?chatbot=general': () => jsonResponse([conversation('c1', 'De general')]),
    'GET /conversations?chatbot=rrhh': () => jsonResponse([conversation('c2', 'De RRHH')]),
    'GET /chat/config?chatbot=general': () =>
      jsonResponse({ welcome_message: 'Hola general', suggested_questions: [] }),
    'GET /chat/config?chatbot=rrhh': () =>
      jsonResponse({ welcome_message: 'Hola RRHH', suggested_questions: [] }),
    ...overrides,
  })
}

const history = () => screen.findByRole('navigation', { name: 'Historial de conversaciones' })

describe('Elegir chatbot', () => {
  it('con uno solo se entra directamente', async () => {
    api(['rrhh'])
    renderApp()
    expect(await screen.findByText('Hola RRHH')).toBeVisible()
    expect(await screen.findByRole('link', { name: 'De RRHH' })).toHaveAttribute('href', '/c/c2')
    expect(screen.queryByRole('link', { name: 'Cambiar de chatbot' })).toBeNull()
  })

  it('con varios se elige, cada uno con su historial, y se puede cambiar', async () => {
    api(['general', 'rrhh'])
    renderApp()
    expect(await screen.findByRole('heading', { level: 1, name: 'Elige un chatbot' })).toBeVisible()
    expect(screen.getByText('Sobre rrhh')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Menú' })).toBeNull()
    await userEvent.click(screen.getByRole('link', { name: 'Chatbot rrhh' }))

    expect(await screen.findByText('Hola RRHH')).toBeVisible()
    expect(within(await history()).getByRole('link', { name: 'De RRHH' })).toHaveAttribute(
      'href',
      '/b/rrhh/c/c2',
    )
    expect(screen.queryByText('De general')).toBeNull()
    expect(screen.getByRole('banner')).toHaveTextContent('Chatbot rrhh')

    await userEvent.click(screen.getByRole('link', { name: 'Cambiar de chatbot' }))
    await userEvent.click(await screen.findByRole('link', { name: 'Chatbot general' }))
    expect(await screen.findByText('Hola general')).toBeVisible()
    expect(within(await history()).getByRole('link', { name: 'De general' })).toBeVisible()
    expect(screen.queryByText('De RRHH')).toBeNull()
  })

  it('las preguntas van al chatbot elegido', async () => {
    const mock = api(['general', 'rrhh'], {
      'POST /chat': () =>
        sseResponse([
          ['conversation', { id: 'c2', title: 'De RRHH', user_message_id: 1 }],
          ['token', { content: 'Respuesta' }],
          ['done', { message_id: 2 }],
        ]),
      'GET /conversations/c2/messages': () =>
        jsonResponse([
          { id: 1, role: 'user', content: '¿Qué?', created_at: '' },
          { id: 2, role: 'assistant', content: 'Respuesta', created_at: '' },
        ]),
      'GET /documents?chatbot=rrhh': () => jsonResponse([]),
    })
    renderApp('/b/rrhh')
    await userEvent.type(await screen.findByLabelText('Escribe tu mensaje'), '¿Qué?{Enter}')
    expect(await screen.findByText('Respuesta')).toBeVisible()
    const call = mock.mock.calls.find(([url]) => url === '/api/v1/chat')
    expect(JSON.parse(call![1]!.body as string)).toEqual({
      message: '¿Qué?',
      conversation_id: null,
      chatbot: 'rrhh',
    })
    // La conversación nueva sigue en el chatbot; «Nueva conversación», también.
    expect(await screen.findByRole('link', { name: 'De RRHH' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Nueva conversación' }))
    expect(await screen.findByText('Hola RRHH')).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: /Buscar en/ }))
    await waitFor(() =>
      expect(mock.mock.calls.some(([url]) => url === '/api/v1/documents?chatbot=rrhh')).toBe(true),
    )
  })

  it('los enlaces anteriores a una conversación llevan a su chatbot', async () => {
    api(['general', 'rrhh'], {
      'GET /conversations/c2': () =>
        jsonResponse({ ...conversation('c2', 'De RRHH'), chatbot: 'rrhh' }),
      'GET /conversations/c2/messages': () =>
        jsonResponse([{ id: 1, role: 'user', content: 'Mi pregunta', created_at: '' }]),
    })
    renderApp('/c/c2')
    expect(await screen.findByText('Mi pregunta')).toBeVisible()
    expect(await screen.findByRole('link', { name: 'De RRHH' })).toHaveAttribute(
      'href',
      '/b/rrhh/c/c2',
    )
  })

  it('avisa si la conversación del enlace no existe', async () => {
    api(['general', 'rrhh'], { 'GET /conversations/zz': () => jsonResponse({}, 404) })
    renderApp('/c/zz')
    expect(await screen.findByRole('alert')).toBeVisible()
    expect(screen.getByRole('link', { name: 'Cambiar de chatbot' })).toHaveAttribute('href', '/')
  })

  it('avisa si no se puede usar el chatbot de la dirección', async () => {
    api(['general', 'rrhh'])
    renderApp('/b/otro')
    expect(await screen.findByRole('alert')).toHaveTextContent('no tienes acceso')
    await userEvent.click(screen.getByRole('link', { name: 'Cambiar de chatbot' }))
    expect(await screen.findByRole('heading', { name: 'Elige un chatbot' })).toBeVisible()
  })

  it('avisa si no hay ninguno', async () => {
    api([])
    renderApp()
    expect(await screen.findByRole('alert')).toHaveTextContent('No hay ningún chatbot disponible')
  })

  it('si no se puede consultar la lista, se usa el de la dirección', async () => {
    api([], { 'GET /chatbots': () => jsonResponse({}, 500) })
    renderApp('/b/rrhh')
    expect(await screen.findByText('Hola RRHH')).toBeVisible()
  })

  it('al perder el acceso se vuelve a comprobar', async () => {
    let slugs = ['general', 'rrhh']
    api([], {
      'GET /chatbots': () => jsonResponse(slugs.map(chatbot)),
      'GET /conversations?chatbot=rrhh': () => {
        slugs = ['general']
        return jsonResponse({}, 404)
      },
    })
    renderApp('/b/rrhh')
    expect(await screen.findByText('Este chatbot no existe o no tienes acceso a él.')).toBeVisible()
  })
})
