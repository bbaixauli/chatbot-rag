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
}

export interface NewChatbot {
  slug: string
  title: string
  description: string
  ldap_group_dn: string | null
}

export type ChatbotChanges = Partial<Omit<NewChatbot, 'slug'> & { enabled: boolean }>

export const CHATBOTS_KEY = ['admin', 'chatbots'] as const

/** Añade a la ruta el chatbot (sin él, el servidor usa el predeterminado). */
export function forChatbot(path: string, chatbot?: string): string {
  if (!chatbot) return path
  return `${path}${path.includes('?') ? '&' : '?'}chatbot=${encodeURIComponent(chatbot)}`
}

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
