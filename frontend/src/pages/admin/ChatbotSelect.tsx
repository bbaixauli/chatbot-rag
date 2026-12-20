import { useId } from 'react'
import { t } from '../../i18n/es'
import { useAdminChatbots, useSelectedChatbot } from './chatbot'

/**
 * Selector del chatbot que se administra o, con `allowAll`, por el que se filtra. Con un solo
 * chatbot no se muestra. `compact`: en el menú (#160), con la etiqueta solo para lectores de
 * pantalla (el grupo ya se llama «Chatbot»).
 */
export function ChatbotSelect({
  allowAll = false,
  compact = false,
}: {
  allowAll?: boolean
  compact?: boolean
}) {
  const id = useId()
  const chatbots = useAdminChatbots()
  const [selected, select] = useSelectedChatbot()
  if (!chatbots.data || chatbots.data.length < 2) return null
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <label htmlFor={id} className={compact ? 'sr-only' : 'font-medium'}>
        {compact ? t.chatbots.selectAdministered : t.chatbots.select}
      </label>
      <select
        id={id}
        value={selected ?? ''}
        onChange={(e) => select(e.target.value || undefined)}
        className={`campo w-auto max-w-full ${compact ? 'py-1 text-sm' : ''}`}
      >
        {allowAll && <option value="">{t.chatbots.all}</option>}
        {chatbots.data.map((c) => (
          // Al administrar, el predeterminado es el que se usa sin indicar ninguno.
          <option key={c.slug} value={c.is_default && !allowAll ? '' : c.slug}>
            {c.enabled ? c.title : t.chatbots.disabledOption(c.title)}
          </option>
        ))}
      </select>
    </div>
  )
}
