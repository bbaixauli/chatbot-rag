import { QueryClientProvider } from '@tanstack/react-query'
import { Menu, X } from 'lucide-react'
import { Fragment, useEffect, useState } from 'react'
import {
  BrowserRouter,
  Link,
  Navigate,
  Outlet,
  Route,
  Routes,
  useLocation,
  useParams,
} from 'react-router'
import { RequireUser } from './auth/RequireUser'
import { HealthBadge } from './components/HealthBadge'
import { AppFooter, Brand, MAIN_ID, SkipLink } from './components/PageChrome'
import { SIDEBAR_ID, Sidebar } from './components/Sidebar'
import { UserMenu } from './components/UserMenu'
import { ChatbotContext, useChatbots, type CurrentChatbot } from './hooks/useChatbot'
import { t } from './i18n/es'
import { ChatPage } from './pages/ChatPage'
import {
  ChatbotUnavailable,
  ChooseChatbotPage,
  ConversationRedirect,
} from './pages/ChooseChatbotPage'
import { UserLoginPage } from './pages/UserLoginPage'
import { createQueryClient } from './queryClient'
import { AdminLayout } from './pages/admin/AdminLayout'
import { AppearancePage } from './pages/admin/AppearancePage'
import { AuditPage } from './pages/admin/AuditPage'
import { ChatStartPage } from './pages/admin/ChatStartPage'
import { DashboardPage } from './pages/admin/DashboardPage'
import { StatusPage } from './pages/admin/StatusPage'
import { ChatbotsPage } from './pages/admin/ChatbotsPage'
import { ConfigPage } from './pages/admin/ConfigPage'
import { DocumentsPage } from './pages/admin/DocumentsPage'
import { LoginPage } from './pages/admin/LoginPage'
import { PromptPage } from './pages/admin/PromptPage'
import { WidgetPage } from './pages/admin/WidgetPage'

export function Layout() {
  const location = useLocation()
  const { slug, conversationId } = useParams()
  const chatbots = useChatbots()
  // El menú plegado (pantallas estrechas) se abre para la página actual: al navegar se
  // cierra solo. También se cierra con Esc.
  const [menuOpenAt, setMenuOpenAt] = useState<string | null>(null)
  const menuOpen = menuOpenAt === location.pathname
  const setMenuOpen = (open: boolean) => setMenuOpenAt(open ? location.pathname : null)
  useEffect(() => {
    if (!menuOpen) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setMenuOpenAt(null)
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [menuOpen])

  const list = chatbots.data
  const many = list !== undefined && list.length > 1
  // Con uno solo se entra directamente; con varios, el de la dirección.
  const found = slug ? list?.find((c) => c.slug === slug) : many ? undefined : list?.[0]
  let current: CurrentChatbot | null = null
  let content = <p className="p-6 text-texto-secundario">{t.common.loading}</p>
  if (chatbots.isError && !list) {
    // Si no se puede consultar la lista, el de la dirección o el predeterminado: el servidor
    // comprueba el acceso igualmente.
    current = { slug, base: slug ? `/b/${slug}` : '' }
  } else if (found) {
    current = { slug: found.slug, title: found.title, base: slug ? `/b/${slug}` : '' }
  } else if (list) {
    if (slug || !many) content = <ChatbotUnavailable none={list.length === 0} />
    else if (conversationId) content = <ConversationRedirect id={conversationId} />
    else content = <ChooseChatbotPage chatbots={list} />
  }

  return (
    <div className="flex h-full flex-col bg-fondo-alt text-texto">
      <SkipLink />
      <header className="cabecera flex min-h-14 flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-borde bg-cabecera px-4 py-2 text-sobre-cabecera md:min-h-16 md:px-6">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          {current && (
            <button
              type="button"
              className="btn btn-cabecera md:hidden"
              aria-expanded={menuOpen}
              aria-controls={SIDEBAR_ID}
              onClick={() => setMenuOpen(!menuOpen)}
            >
              {menuOpen ? <X aria-hidden size={20} /> : <Menu aria-hidden size={20} />}
              {t.nav.menu}
            </button>
          )}
          <Brand section={many ? current?.title : undefined} />
          {many && current && (
            <Link to="/" className="text-sm text-sobre-cabecera">
              {t.chooseChatbot.change}
            </Link>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <HealthBadge />
          <UserMenu />
        </div>
      </header>
      <div className="relative flex min-h-0 flex-1">
        {current ? (
          <ChatbotContext value={current}>
            {/* Al cambiar de chatbot se empieza de nuevo (historial, respuesta en curso…). */}
            <Fragment key={current.slug ?? ''}>
              <Sidebar open={menuOpen} onNavigate={() => setMenuOpenAt(null)} />
              <main id={MAIN_ID} tabIndex={-1} className="flex min-h-0 min-w-0 flex-1 flex-col">
                <Outlet />
              </main>
            </Fragment>
          </ChatbotContext>
        ) : (
          <main id={MAIN_ID} tabIndex={-1} className="flex min-h-0 min-w-0 flex-1 flex-col">
            {content}
          </main>
        )}
      </div>
      <AppFooter />
    </div>
  )
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="login" element={<UserLoginPage />} />
      <Route
        element={
          <RequireUser>
            <Layout />
          </RequireUser>
        }
      >
        <Route index element={<ChatPage />} />
        <Route path="c/:conversationId" element={<ChatPage />} />
        <Route path="b/:slug" element={<ChatPage />} />
        <Route path="b/:slug/c/:conversationId" element={<ChatPage />} />
      </Route>
      <Route path="admin/login" element={<LoginPage />} />
      <Route path="admin" element={<AdminLayout />}>
        <Route index element={<Navigate to="dashboard" replace />} />
        <Route path="dashboard" element={<DashboardPage />} />
        <Route path="status" element={<StatusPage />} />
        <Route path="audit" element={<AuditPage />} />
        <Route path="chatbots" element={<ChatbotsPage />} />
        <Route path="prompt" element={<PromptPage />} />
        <Route path="documents" element={<DocumentsPage />} />
        <Route path="chat" element={<ChatStartPage />} />
        <Route path="appearance" element={<AppearancePage />} />
        <Route path="config" element={<ConfigPage />} />
        <Route path="config/:section" element={<ConfigPage />} />
        <Route path="widget" element={<WidgetPage />} />
      </Route>
    </Routes>
  )
}

export default function App() {
  const [queryClient] = useState(() =>
    createQueryClient({ defaultOptions: { queries: { retry: 1, staleTime: 5_000 } } }),
  )
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </QueryClientProvider>
  )
}
