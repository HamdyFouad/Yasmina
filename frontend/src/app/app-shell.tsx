import * as React from 'react'
import { Navigate, Outlet, useLocation } from 'react-router-dom'
import {
  Activity,
  BarChart3,
  Building2,
  ChevronDown,
  FileText,
  Inbox,
  LayoutDashboard,
  Loader2,
  LogOut,
  Mail,
  Menu,
  ReceiptText,
  ScrollText,
  Settings,
  ShieldCheck,
  ShoppingCart,
  Store,
  Tags,
  Target,
  Trophy,
  Truck,
  Users,
  X,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { NavLink, useNavigate } from 'react-router-dom'
import { toast } from 'sonner'

import { BrandMark, BrandWordmark } from '@/components/brand'
import { Avatar, AvatarFallback } from '@/components/ui/avatar'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Separator } from '@/components/ui/separator'
import { useAuth } from '@/features/auth/auth-context'
import { NotificationCenter } from '@/features/notifications/notification-center'
import { BRAND_TAGLINE } from '@/lib/branding-api'
import { API_BASE_URL } from '@/lib/env'
import { cn, titleCase } from '@/lib/utils'
import type { Role } from '@/types/auth'

interface NavItem {
  to: string
  label: string
  icon: LucideIcon
  end: boolean
  roles?: Role[]
}

type NavBlock =
  | { kind: 'items'; items: NavItem[] }
  | { kind: 'subgroup'; label: string; items: NavItem[] }

interface NavSection {
  id: string
  label: string
  blocks: NavBlock[]
}

const NAV_SECTIONS: NavSection[] = [
  {
    id: 'overview',
    label: 'Overview',
    blocks: [
      {
        kind: 'items',
        items: [
          { to: '/', label: 'Overview', icon: LayoutDashboard, end: true },
          { to: '/company-profile', label: 'Bid Fit Profile', icon: Target, end: false },
          {
            to: '/audit',
            label: 'Audit Logs',
            icon: ScrollText,
            end: false,
            roles: ['admin'],
          },
        ],
      },
    ],
  },
  {
    id: 'tenders-market',
    label: 'Tenders & Market Intelligence',
    blocks: [
      {
        kind: 'items',
        items: [
          { to: '/tenders', label: 'Tenders', icon: FileText, end: false },
          { to: '/market-intelligence', label: 'Market Winners', icon: Trophy, end: false },
          { to: '/private-sector', label: 'Private Sector', icon: Store, end: false },
        ],
      },
    ],
  },
  {
    id: 'commercial-operations',
    label: 'Commercial & Operations',
    blocks: [
      {
        kind: 'items',
        items: [
          { to: '/offers', label: 'Offers', icon: Tags, end: false },
          { to: '/procurement', label: 'Procurement', icon: ShoppingCart, end: false },
          { to: '/invoices', label: 'Invoices', icon: ReceiptText, end: false },
          { to: '/reporting', label: 'Reporting', icon: BarChart3, end: false },
        ],
      },
    ],
  },
  {
    id: 'administration-integrations',
    label: 'Administration & Integrations',
    blocks: [
      {
        kind: 'subgroup',
        label: 'Master Data',
        items: [
          {
            to: '/master-data/suppliers',
            label: 'Suppliers',
            icon: Truck,
            end: false,
            roles: ['admin', 'sales', 'approver', 'viewer'],
          },
          {
            to: '/master-data/customers',
            label: 'Customers',
            icon: Building2,
            end: false,
            roles: ['admin', 'sales', 'approver', 'viewer'],
          },
        ],
      },
      {
        kind: 'items',
        items: [
          {
            to: '/email-accounts',
            label: 'Email Accounts',
            icon: Mail,
            end: false,
            roles: ['admin', 'sales', 'approver', 'viewer'],
          },
          {
            to: '/admin/catalog',
            label: 'Catalog',
            icon: ShieldCheck,
            end: false,
            roles: ['admin'],
          },
          {
            to: '/admin/users',
            label: 'Users',
            icon: Users,
            end: false,
            roles: ['admin'],
          },
        ],
      },
      {
        kind: 'subgroup',
        label: 'Ops / Outbox',
        items: [
          {
            to: '/ops/outbox',
            label: 'Outbox',
            icon: Inbox,
            end: false,
            roles: ['admin', 'approver', 'viewer'],
          },
          {
            to: '/ops/workers',
            label: 'Workers & Ingestion',
            icon: Activity,
            end: false,
            roles: ['admin'],
          },
        ],
      },
      {
        kind: 'items',
        items: [{ to: '/settings', label: 'Settings', icon: Settings, end: false }],
      },
    ],
  },
]

function SidebarNavLink({
  item,
  onNavigate,
}: {
  item: NavItem
  onNavigate?: (() => void) | undefined
}) {
  return (
    <NavLink
      to={item.to}
      end={item.end}
      onClick={onNavigate}
      className={({ isActive }) =>
        cn(
          'flex items-center gap-2.5 rounded-md px-3 py-2 text-sm font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground',
          isActive && 'bg-primary/10 text-primary hover:bg-primary/10 hover:text-primary',
        )
      }
    >
      <item.icon className="h-4 w-4" aria-hidden="true" />
      {item.label}
    </NavLink>
  )
}

function SidebarContent({
  onNavigate,
  idPrefix,
}: {
  onNavigate?: () => void
  idPrefix: string
}) {
  const { user, roles, hasRole } = useAuth()
  const [collapsed, setCollapsed] = React.useState<ReadonlySet<string>>(new Set())

  const toggleSection = (sectionId: string): void => {
    setCollapsed((current) => {
      const next = new Set(current)
      if (next.has(sectionId)) {
        next.delete(sectionId)
      } else {
        next.add(sectionId)
      }
      return next
    })
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex h-16 items-center px-5">
        <BrandWordmark />
      </div>
      <Separator />
      <nav className="flex-1 space-y-4 overflow-y-auto px-3 py-4" aria-label="Primary">
        {NAV_SECTIONS.map((section) => {
          const blocks = section.blocks
            .map((block) => ({
              ...block,
              items: block.items.filter((item) => !item.roles || hasRole(...item.roles)),
            }))
            .filter((block) => block.items.length > 0)
          if (blocks.length === 0) {
            return null
          }
          const expanded = !collapsed.has(section.id)
          const panelId = `${idPrefix}-nav-section-${section.id}`
          return (
            <div key={section.id} className="space-y-1">
              <h2 className="m-0 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                <button
                  type="button"
                  className="flex w-full items-center justify-between gap-2 rounded-md px-3 py-1.5 text-left text-[11px] font-semibold uppercase tracking-wide text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                  aria-expanded={expanded}
                  aria-controls={panelId}
                  onClick={() => toggleSection(section.id)}
                >
                  <span>{section.label}</span>
                  <ChevronDown
                    className={cn(
                      'h-3.5 w-3.5 shrink-0 transition-transform',
                      !expanded && '-rotate-90',
                    )}
                    aria-hidden="true"
                  />
                </button>
              </h2>
              <div id={panelId} hidden={!expanded} className="space-y-1">
                {blocks.map((block, index) =>
                  block.kind === 'subgroup' ? (
                    <div key={`${section.id}-${block.label}`} className="space-y-1">
                      <p className="px-3 pb-0.5 pt-2 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground/80">
                        {block.label}
                      </p>
                      <ul className="space-y-1">
                        {block.items.map((item) => (
                          <li key={item.to}>
                            <SidebarNavLink item={item} onNavigate={onNavigate} />
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : (
                    <ul key={`${section.id}-items-${index}`} className="space-y-1">
                      {block.items.map((item) => (
                        <li key={item.to}>
                          <SidebarNavLink item={item} onNavigate={onNavigate} />
                        </li>
                      ))}
                    </ul>
                  ),
                )}
              </div>
            </div>
          )
        })}
      </nav>
      <div className="space-y-3 px-5 pb-5">
        <Separator />
        <div className="space-y-1 text-[11px] text-muted-foreground">
          <div className="font-medium text-foreground">Signed in as</div>
          <div className="truncate">{user?.subject ?? '—'}</div>
          <div className="flex flex-wrap gap-1 pt-1">
            {roles.map((role) => (
              <Badge key={role} variant="secondary" className="px-1.5 py-0 text-[10px]">
                {titleCase(role)}
              </Badge>
            ))}
          </div>
        </div>
        <div className="rounded-md bg-muted px-2.5 py-2 font-mono text-[10px] leading-relaxed text-muted-foreground">
          API
          <br />
          <span className="break-all">{API_BASE_URL}</span>
        </div>
      </div>
    </div>
  )
}

function Header({ onOpenMobileNav }: { onOpenMobileNav: () => void }) {
  const { user, logout, hasRole } = useAuth()
  const navigate = useNavigate()
  const [loggingOut, setLoggingOut] = React.useState(false)

  const initials = (user?.subject ?? '?')
    .split(/[\s._-]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part.charAt(0).toUpperCase())
    .join('')

  const handleLogout = async (): Promise<void> => {
    setLoggingOut(true)
    try {
      await logout()
      toast.success('Signed out')
      navigate('/login', { replace: true })
    } finally {
      setLoggingOut(false)
    }
  }

  return (
    <header className="flex h-16 items-center justify-between gap-3 border-b border-border bg-card/80 px-4 backdrop-blur sm:px-6">
      <div className="flex items-center gap-2">
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="lg:hidden"
          onClick={onOpenMobileNav}
          aria-label="Open navigation"
        >
          <Menu />
        </Button>
        <div className="flex items-center gap-2">
          <BrandMark className="h-8 w-8" />
          <div className="leading-tight">
            <div className="text-sm font-semibold tracking-tight">Yasmina</div>
            <div className="text-[11px] font-medium text-muted-foreground">{BRAND_TAGLINE}</div>
          </div>
        </div>
      </div>

      <div className="flex items-center gap-1">
        <NotificationCenter />
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" className="h-10 gap-2 px-2">
            <Avatar className="h-8 w-8">
              <AvatarFallback>{initials || 'Y'}</AvatarFallback>
            </Avatar>
            <span className="hidden max-w-40 truncate text-sm font-medium sm:inline">
              {user?.subject ?? 'Account'}
            </span>
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-56">
          <DropdownMenuLabel>Signed in</DropdownMenuLabel>
          <div className="px-2 pb-2 text-xs text-muted-foreground">
            <div className="truncate font-medium text-foreground">{user?.subject}</div>
            <div className="truncate">{user?.roles.map(titleCase).join(' · ')}</div>
          </div>
          <DropdownMenuSeparator />
          <DropdownMenuItem
            onSelect={() => {
              navigate('/settings')
            }}
          >
            <Settings className="h-4 w-4" />
            Account settings
          </DropdownMenuItem>
          {hasRole('admin') ? (
            <DropdownMenuItem
              onSelect={() => {
                navigate('/admin/users')
              }}
            >
              <Users className="h-4 w-4" />
              Manage users
            </DropdownMenuItem>
          ) : null}
          <DropdownMenuSeparator />
          <DropdownMenuItem
            onSelect={() => {
              void handleLogout()
            }}
            disabled={loggingOut}
            className="text-destructive focus:text-destructive"
          >
            <LogOut className="h-4 w-4" />
            Sign out
          </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </header>
  )
}

export function RequireAuth() {
  const { status } = useAuth()
  const location = useLocation()

  if (status === 'loading') {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" aria-label="Loading" />
      </div>
    )
  }

  if (status === 'unauthenticated') {
    return (
      <Navigate
        to="/login"
        replace
        state={{ from: `${location.pathname}${location.search}` }}
      />
    )
  }

  return <Outlet />
}

export function RequireRoles({
  roles,
  children,
}: {
  roles: Role[]
  children: React.ReactNode
}) {
  const { status, hasRole } = useAuth()

  if (status === 'loading') {
    return (
      <div className="flex min-h-[40vh] items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" aria-label="Loading" />
      </div>
    )
  }

  if (!hasRole(...roles)) {
    return <Navigate to="/" replace />
  }

  return <>{children}</>
}

export function RequireAdmin({ children }: { children: React.ReactNode }) {
  return <RequireRoles roles={['admin']}>{children}</RequireRoles>
}

export function AppShell() {
  const [mobileOpen, setMobileOpen] = React.useState(false)

  React.useEffect(() => {
    if (!mobileOpen) {
      return
    }
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') {
        setMobileOpen(false)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [mobileOpen])

  return (
    <div className="flex min-h-screen bg-background">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:z-50 focus:rounded-md focus:bg-card focus:px-3 focus:py-2 focus:text-sm focus:font-medium focus:shadow"
      >
        Skip to main content
      </a>
      <aside className="hidden w-64 shrink-0 border-r border-border bg-card lg:block">
        <SidebarContent idPrefix="desktop" />
      </aside>

      {mobileOpen ? (
        <div className="fixed inset-0 z-50 lg:hidden">
          <button
            type="button"
            className="absolute inset-0 bg-slate-950/50"
            aria-label="Close navigation"
            onClick={() => setMobileOpen(false)}
          />
          <aside className="relative flex h-full w-72 flex-col border-r border-border bg-card shadow-xl">
            <div className="absolute right-3 top-4">
              <Button
                type="button"
                variant="ghost"
                size="icon"
                onClick={() => setMobileOpen(false)}
                aria-label="Close navigation"
              >
                <X />
              </Button>
            </div>
            <SidebarContent idPrefix="mobile" onNavigate={() => setMobileOpen(false)} />
          </aside>
        </div>
      ) : null}

      <div className="flex min-w-0 flex-1 flex-col">
        <Header onOpenMobileNav={() => setMobileOpen(true)} />
        <main id="main-content" className="flex-1 overflow-y-auto px-4 py-6 sm:px-6 lg:px-8">
          <div className="mx-auto w-full max-w-6xl space-y-6">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  )
}
