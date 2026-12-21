import { forChatbot } from './chatbots'
import { apiGet, apiRequest, type ChatConfig } from './client'

export interface AdminSession {
  authenticated: boolean
  username: string | null
  enabled: boolean
  /** Roles (ausentes en sesiones antiguas: se tratan como administrador). */
  is_admin?: boolean
  is_auditor?: boolean
  /** Es la cuenta local de administración: puede cambiar su contraseña (#164). */
  is_local?: boolean
}

export interface SystemPrompt {
  content: string
  version_id: number | null
  updated_at: string | null
  is_default: boolean
}

export interface PromptVersion {
  id: number
  content: string
  created_by: string
  created_at: string
}

export const getAdminSession = () => apiGet<AdminSession>('/admin/session')

/** Cambia la contraseña de la cuenta local de administración (#164). */
export const changeLocalPassword = (currentPassword: string, newPassword: string) =>
  apiRequest<void>('/admin/password', {
    method: 'PUT',
    body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
  })

export const login = (username: string, password: string) =>
  apiRequest<AdminSession>('/admin/session', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  })

export const logout = () => apiRequest<void>('/admin/session', { method: 'DELETE' })

export const getPrompt = (chatbot?: string) =>
  apiGet<SystemPrompt>(forChatbot('/admin/prompt', chatbot))

export const savePrompt = (content: string, chatbot?: string) =>
  apiRequest<SystemPrompt>(forChatbot('/admin/prompt', chatbot), {
    method: 'PUT',
    body: JSON.stringify({ content }),
  })

export const listPromptVersions = (chatbot?: string) =>
  apiGet<PromptVersion[]>(forChatbot('/admin/prompt/versions', chatbot))

export const restorePromptVersion = (id: number, chatbot?: string) =>
  apiRequest<SystemPrompt>(forChatbot(`/admin/prompt/versions/${id}/restore`, chatbot), {
    method: 'POST',
  })

/** Ajustes de acceso: con LDAP se ofrece `anonymous_allowed`; sin LDAP, `private_sessions`. */
export interface AccessConfig {
  mode: 'none' | 'ldap'
  anonymous_allowed: boolean
  private_sessions: boolean
}

export const getAccessConfig = (chatbot?: string) =>
  apiGet<AccessConfig>(forChatbot('/admin/access', chatbot))

export const saveAccessConfig = (
  change: { anonymous_allowed: boolean } | { private_sessions: boolean },
  chatbot?: string,
) =>
  apiRequest<AccessConfig>(forChatbot('/admin/access', chatbot), {
    method: 'PUT',
    body: JSON.stringify(change),
  })

export const getAdminChatConfig = (chatbot?: string) =>
  apiGet<ChatConfig>(forChatbot('/admin/chat-config', chatbot))

export const saveChatConfig = (config: ChatConfig, chatbot?: string) =>
  apiRequest<ChatConfig>(forChatbot('/admin/chat-config', chatbot), {
    method: 'PUT',
    body: JSON.stringify(config),
  })
