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
export const widgetSnippet = (origin: string) =>
  `<script src="${origin}${WIDGET_SCRIPT_PATH}" async></script>`

export const getWidget = () => apiGet<AdminWidget>('/admin/widget')

export const saveWidget = (settings: WidgetSettings) =>
  apiRequest<AdminWidget>('/admin/widget', { method: 'PUT', body: JSON.stringify(settings) })

export const uploadWidgetIcon = (file: File) => apiUpload<AdminWidget>('/admin/widget/icon', file)

export const deleteWidgetIcon = () =>
  apiRequest<AdminWidget>('/admin/widget/icon', { method: 'DELETE' })
