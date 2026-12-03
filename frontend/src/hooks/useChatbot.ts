import { useQuery } from '@tanstack/react-query'
import { createContext, useContext } from 'react'
import { CHATBOTS_KEY, listChatbots } from '../api/client'

/** Chatbot con el que se está hablando (#130). */
export interface CurrentChatbot {
  /** Identificador; sin él (no se pudo consultar la lista), el predeterminado. */
  slug?: string
  title?: string
  /** Principio de las direcciones de sus conversaciones: vacío si no hay que elegir. */
  base: string
}

export const ChatbotContext = createContext<CurrentChatbot>({ base: '' })

export const useChatbot = () => useContext(ChatbotContext)

/** Los chatbots que puede usar quien está conectado. */
export const useChatbots = () => useQuery({ queryKey: CHATBOTS_KEY, queryFn: listChatbots })

/** Dirección de una conversación nueva del chatbot. */
export const newConversationPath = ({ base }: CurrentChatbot) => base || '/'
