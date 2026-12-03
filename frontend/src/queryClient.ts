import { QueryCache, QueryClient, type QueryClientConfig } from '@tanstack/react-query'
import { ApiError, CHATBOTS_KEY } from './api/client'
import { AUTH_SESSION_KEY } from './auth/session'
import { ADMIN_SESSION_KEY } from './pages/admin/session'

const BY_CHATBOT = new Set<unknown>(['conversations', 'chat-config', 'indexed-documents'])

/**
 * Cliente de React Query de la aplicación. Si una consulta responde 401 (sesión caducada),
 * se vuelve a comprobar la sesión para que los guards redirijan al inicio de sesión.
 */
export function createQueryClient(config: QueryClientConfig = {}) {
  const client: QueryClient = new QueryClient({
    ...config,
    queryCache: new QueryCache({
      onError: (error, query) => {
        if (!(error instanceof ApiError)) return
        // Se ha perdido el acceso al chatbot: se vuelve a comprobar cuáles se pueden usar.
        if (error.status === 404 && BY_CHATBOT.has(query.queryKey[0])) {
          void client.invalidateQueries({ queryKey: CHATBOTS_KEY })
        }
        if (error.status !== 401) return
        const isAdminQuery = query.queryKey[0] === 'admin'
        void client.invalidateQueries({
          queryKey: isAdminQuery ? ADMIN_SESSION_KEY : AUTH_SESSION_KEY,
        })
      },
    }),
  })
  return client
}
