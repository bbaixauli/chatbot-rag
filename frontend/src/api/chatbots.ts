import { apiGet, apiRequest } from './client'

/** Chatbot en la administración (#130). */
export interface AdminChatbot {
  id: number
  /** Identificador en las direcciones y en el widget: no se puede cambiar. */
  slug: string
  title: string
  description: string
  enabled: boolean
  is_default: boolean
  anonymous_allowed: boolean
  ldap_group_dn: string | null
  documents: number
  conversations: number
  /** Ajustes propios de búsqueda y del modelo (#163); los que no están se heredan. */
  overrides: ChatbotOverrides
}

/** Ajustes que un chatbot puede tener propios (#163). */
export interface ChatbotOverrides {
  top_k?: number
  min_score?: number
  neighbor_chunks?: number
  full_document_max_chars?: number
  detect_document_names?: boolean
  detect_category_names?: boolean
  temperature?: number
}

export interface NewChatbot {
  slug: string
  title: string
  description: string
  ldap_group_dn: string | null
}

export type ChatbotChanges = Partial<
  Omit<NewChatbot, 'slug'> & { enabled: boolean; overrides: ChatbotOverrides }
>

export const ADMIN_CHATBOTS_KEY = ['admin', 'chatbots'] as const

export { forChatbot } from './client'

export const listAdminChatbots = () => apiGet<AdminChatbot[]>('/admin/chatbots')

export const createChatbot = (chatbot: NewChatbot) =>
  apiRequest<AdminChatbot>('/admin/chatbots', { method: 'POST', body: JSON.stringify(chatbot) })

export const updateChatbot = (slug: string, changes: ChatbotChanges) =>
  apiRequest<AdminChatbot>(`/admin/chatbots/${slug}`, {
    method: 'PATCH',
    body: JSON.stringify(changes),
  })

export const deleteChatbot = (slug: string) =>
  apiRequest<void>(`/admin/chatbots/${slug}`, { method: 'DELETE' })
