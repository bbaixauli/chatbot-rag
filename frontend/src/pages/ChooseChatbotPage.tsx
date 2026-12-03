import { useQuery } from '@tanstack/react-query'
import { Link, Navigate } from 'react-router'
import { getConversation, type Chatbot } from '../api/client'
import { usePageTitle } from '../hooks/usePageTitle'
import { t } from '../i18n/es'

/** Elección del chatbot, si se puede usar más de uno (#130). */
export function ChooseChatbotPage({ chatbots }: { chatbots: Chatbot[] }) {
  usePageTitle(t.chooseChatbot.title)
  return (
    <div className="mx-auto flex w-full max-w-4xl flex-col gap-6 overflow-y-auto p-4 md:p-6">
      <div>
        <h1 className="text-2xl font-bold">{t.chooseChatbot.title}</h1>
        <p className="text-sm text-texto-secundario">{t.chooseChatbot.hint}</p>
      </div>
      <ul aria-label={t.chooseChatbot.title} className="grid gap-4 sm:grid-cols-2">
        {chatbots.map((chatbot) => (
          <li
            key={chatbot.slug}
            className="flex flex-col gap-2 rounded-lg border border-borde bg-fondo p-4"
          >
            <h2 className="text-lg font-bold">
              <Link to={`/b/${chatbot.slug}`}>{chatbot.title}</Link>
            </h2>
            {chatbot.description && (
              <p className="text-sm whitespace-pre-line text-texto-secundario">
                {chatbot.description}
              </p>
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}

/** Sin chatbots que usar, o uno que no existe o al que no se tiene acceso. */
export function ChatbotUnavailable({ none }: { none: boolean }) {
  usePageTitle(t.chooseChatbot.unavailableTitle)
  return (
    <div className="mx-auto flex max-w-xl flex-col gap-3 p-6 text-center">
      <h1 className="text-2xl font-bold">{t.chooseChatbot.unavailableTitle}</h1>
      <p role="alert">{none ? t.chooseChatbot.none : t.chooseChatbot.unavailable}</p>
      {!none && <Link to="/">{t.chooseChatbot.change}</Link>}
    </div>
  )
}

/** `/c/<id>` sin chatbot (enlaces anteriores): lleva a la conversación en el suyo. */
export function ConversationRedirect({ id }: { id: string }) {
  const conversation = useQuery({
    queryKey: ['conversation', id],
    queryFn: () => getConversation(id),
    retry: false,
  })
  if (conversation.data) {
    return <Navigate to={`/b/${conversation.data.chatbot}/c/${id}`} replace />
  }
  return conversation.isError ? (
    <div className="flex flex-col gap-3 p-6 text-center">
      <p role="alert" className="text-error">
        {t.chat.notFound}
      </p>
      <Link to="/">{t.chooseChatbot.change}</Link>
    </div>
  ) : (
    <p className="p-6 text-texto-secundario">{t.common.loading}</p>
  )
}
