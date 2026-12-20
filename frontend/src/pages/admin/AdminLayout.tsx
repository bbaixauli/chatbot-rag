import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Menu, X } from 'lucide-react'
import { Fragment, useState } from 'react'
import { Link, Navigate, NavLink, Outlet, useLocation, useNavigate } from 'react-router'
import { logout } from '../../api/admin'
import { getAuditSummary } from '../../api/audit'
import { forChatbot } from '../../api/chatbots'
import { AppFooter, Brand, MAIN_ID, SkipLink } from '../../components/PageChrome'
import { t } from '../../i18n/es'
import { useSelectedChatbot } from './chatbot'
import { ChatbotSelect } from './ChatbotSelect'
import { ADMIN_SESSION_KEY, useAdminSession } from './session'

const ADMIN_NAV_ID = 'secciones-administracion'

/** Secciones propias de cada chatbot (#130). */
const BY_CHATBOT = ['/admin/prompt', '/admin/documents', '/admin/chat', '/admin/widget']

interface NavGroup {
  id: keyof typeof t.nav.groups
  items: { to: string; label: string }[]
}

/** Zona de administración: exige sesión y muestra la navegación de secciones. */
export function AdminLayout() {
  const session = useAdminSession()
  const location = useLocation()
  // El menú plegado (pantallas estrechas) se abre para la sección actual: al cambiar de
  // sección se cierra solo.
  const [menuOpenAt, setMenuOpenAt] = useState<string | null>(null)
  const menuOpen = menuOpenAt === location.pathname
  const setMenuOpen = (open: boolean) => setMenuOpenAt(open ? location.pathname : null)
  const navigate = useNavigate()
  const [chatbot] = useSelectedChatbot()
  const scoped = BY_CHATBOT.includes(location.pathname)
  const queryClient = useQueryClient()

  const signOut = useMutation({
    mutationFn: logout,
    onSuccess: () => {
      queryClient.removeQueries({ queryKey: ['admin'] })
      queryClient.setQueryData(ADMIN_SESSION_KEY, {
        authenticated: false,
        username: null,
        enabled: true,
      })
      navigate('/admin/login')
    },
  })

  // Sesiones sin roles (anteriores a la auditoría): administración completa.
  const isAdmin = session.data?.is_admin ?? true
  const isAuditor = session.data?.is_auditor ?? false
  const auditSummary = useQuery({
    queryKey: ['admin', 'audit', 'summary'],
    queryFn: getAuditSummary,
    enabled: Boolean(session.data?.authenticated && isAuditor),
    refetchInterval: 60_000,
  })

  if (session.isPending) return <p className="p-6 text-texto-secundario">{t.common.loading}</p>
  if (!session.data?.authenticated) {
    return <Navigate to="/admin/login" replace state={{ from: location.pathname }} />
  }
  // Un auditor que no administra solo ve la auditoría.
  if (!isAdmin && !location.pathname.startsWith('/admin/audit')) {
    return <Navigate to="/admin/audit" replace />
  }
  // Secciones agrupadas (#160): las del chatbot elegido, aparte de las de toda la aplicación.
  const groups: NavGroup[] = [
    {
      id: 'supervision',
      items: [
        ...(isAdmin ? [{ to: '/admin/dashboard', label: t.nav.dashboard }] : []),
        ...(isAuditor ? [{ to: '/admin/audit', label: t.nav.audit }] : []),
        ...(isAdmin ? [{ to: '/admin/status', label: t.nav.status }] : []),
      ],
    },
    {
      id: 'chatbot',
      items: isAdmin
        ? [
            { to: '/admin/prompt', label: t.nav.prompt },
            { to: '/admin/documents', label: t.nav.documents },
            { to: '/admin/chat', label: t.nav.chatStart },
            { to: '/admin/widget', label: t.nav.widget },
          ]
        : [],
    },
    {
      id: 'application',
      items: isAdmin
        ? [
            { to: '/admin/chatbots', label: t.nav.chatbots },
            { to: '/admin/appearance', label: t.nav.appearance },
            { to: '/admin/config', label: t.nav.config },
          ]
        : [],
    },
  ]
  const newAlerts = auditSummary.data?.new_alerts ?? 0

  return (
    <div className="flex h-full flex-col bg-fondo-alt text-texto">
      <SkipLink />
      <header className="cabecera flex min-h-14 flex-wrap items-center justify-between gap-x-6 gap-y-2 border-b border-borde bg-cabecera px-4 py-2 text-sobre-cabecera md:min-h-16 md:px-6">
        <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
          <button
            type="button"
            className="btn btn-cabecera md:hidden"
            aria-expanded={menuOpen}
            aria-controls={ADMIN_NAV_ID}
            onClick={() => setMenuOpen(!menuOpen)}
          >
            {menuOpen ? <X aria-hidden size={20} /> : <Menu aria-hidden size={20} />}
            {t.nav.menu}
          </button>
          <Brand section={t.nav.admin} />
        </div>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
          <span>{session.data.username}</span>
          <Link to="/" className="text-sobre-cabecera">
            {t.nav.backToChat}
          </Link>
          <button type="button" onClick={() => signOut.mutate()} className="btn btn-cabecera">
            {t.nav.logout}
          </button>
        </div>
      </header>
      <nav
        id={ADMIN_NAV_ID}
        aria-label={t.nav.admin}
        className={`${menuOpen ? 'flex' : 'hidden'} flex-col gap-3 border-b border-borde bg-fondo px-4 py-2 md:flex md:flex-row md:flex-wrap md:items-end md:gap-x-6 md:px-6`}
      >
        {groups
          .filter((group) => group.items.length)
          .map((group) => (
            <div key={group.id} className="flex flex-col gap-1 md:min-w-0">
              {/* Misma altura que el selector de chatbot: las etiquetas de los grupos quedan alineadas. */}
              <div className="flex min-h-10 flex-wrap items-center gap-x-3 gap-y-1 px-3">
                <span
                  id={`${ADMIN_NAV_ID}-${group.id}`}
                  className="text-xs font-semibold tracking-wide text-texto-secundario uppercase"
                >
                  {t.nav.groups[group.id]}
                </span>
                {/* El chatbot elegido solo afecta a las secciones de su grupo. */}
                {group.id === 'chatbot' && <ChatbotSelect compact />}
              </div>
              <ul
                aria-labelledby={`${ADMIN_NAV_ID}-${group.id}`}
                className="flex flex-col gap-1 md:flex-row md:flex-wrap"
              >
                {group.items.map((item) => (
                  <li key={item.to}>
                    <NavLink
                      // Al cambiar de sección se sigue con el mismo chatbot.
                      to={BY_CHATBOT.includes(item.to) ? forChatbot(item.to, chatbot) : item.to}
                      className="nav-item gap-2 text-sm"
                    >
                      {item.label}{' '}
                      {item.to === '/admin/audit' && newAlerts > 0 && (
                        // Número de avisos nuevos (con texto para lectores de pantalla).
                        <span className="rounded border border-error bg-error-suave px-1.5 text-xs font-semibold text-error">
                          {newAlerts}{' '}
                          <span className="sr-only">{t.audit.newAlertsBadge(newAlerts)}</span>
                        </span>
                      )}
                    </NavLink>
                  </li>
                ))}
              </ul>
            </div>
          ))}
      </nav>
      <main id={MAIN_ID} tabIndex={-1} className="flex-1 overflow-y-auto p-4 md:p-6">
        {/* Al cambiar de chatbot, la sección empieza de nuevo (formularios, avisos…). */}
        <Fragment key={scoped ? (chatbot ?? '') : 'todos'}>
          <Outlet />
        </Fragment>
      </main>
      <AppFooter />
    </div>
  )
}
