import { forChatbot } from './chatbots'
import { apiGet, apiRequest, apiUpload } from './client'

/** Widget para otras webs (#31): configuración en la administración. */
export interface WidgetSettings {
  enabled: boolean
  allowed_origins: string[]
  title: string
  button_label: string
  position: 'right' | 'left'
}

export interface AdminWidget extends WidgetSettings {
  icon_url: string | null
  /** Si el widget funciona ahora mismo y, si no, por qué. */
  available: boolean
  unavailable_reason: string | null
}

export const WIDGET_SCRIPT_PATH = '/widget/chatbot.js'

/** Código que se pega en la web anfitriona. */
export const widgetSnippet = (origin: string, chatbot?: string) =>
  `<script src="${origin}${WIDGET_SCRIPT_PATH}"${chatbot ? ` data-chatbot="${chatbot}"` : ''} async></script>`

export const getWidget = (chatbot?: string) =>
  apiGet<AdminWidget>(forChatbot('/admin/widget', chatbot))

export const saveWidget = (settings: WidgetSettings, chatbot?: string) =>
  apiRequest<AdminWidget>(forChatbot('/admin/widget', chatbot), {
    method: 'PUT',
    body: JSON.stringify(settings),
  })

export const uploadWidgetIcon = (file: File, chatbot?: string) =>
  apiUpload<AdminWidget>(forChatbot('/admin/widget/icon', chatbot), file)

export const deleteWidgetIcon = (chatbot?: string) =>
  apiRequest<AdminWidget>(forChatbot('/admin/widget/icon', chatbot), { method: 'DELETE' })
