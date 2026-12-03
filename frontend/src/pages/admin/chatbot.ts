import { useQuery } from '@tanstack/react-query'
import { useSearchParams } from 'react-router'
import { ADMIN_CHATBOTS_KEY, listAdminChatbots } from '../../api/chatbots'

/** Chatbot elegido en la administración (`?chatbot=`); sin él, el predeterminado. */
export function useSelectedChatbot(): [string | undefined, (slug: string | undefined) => void] {
  const [params, setParams] = useSearchParams()
  const select = (slug: string | undefined) =>
    setParams(
      (current) => {
        const next = new URLSearchParams(current)
        if (slug) next.set('chatbot', slug)
        else next.delete('chatbot')
        return next
      },
      { replace: true },
    )
  return [params.get('chatbot') ?? undefined, select]
}

export function useAdminChatbots(enabled = true) {
  return useQuery({ queryKey: ADMIN_CHATBOTS_KEY, queryFn: listAdminChatbots, enabled })
}
