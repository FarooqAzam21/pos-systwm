import { useEffect, useState } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { Bell, Boxes, ChartNoAxesColumn, ChevronDown, CircleDollarSign, ClipboardList, CreditCard, LayoutDashboard, Menu, PanelLeftClose, RotateCcw, Settings as SettingsIcon, ShieldCheck, ShoppingCart, Truck, Users, Wallet, X } from 'lucide-react'
import { useAuth } from '../context/useAuth'
import { useToast } from '../context/useToast'
import { businessService } from '../services/businessService'
import { syncWorkspaceSales } from '../offline/sync'
import OfflineDashboard from '../pages/OfflineDashboard'

function WorkspaceLogo({ logo, name, className }) {
  const initials = name?.trim().split(/\s+/).slice(0, 2).map((part) => part[0]).join('').toUpperCase() || 'B'
  return <span className={`${className} workspace-logo-fallback`} aria-label={`${name || 'Business'} logo`}>
    {initials}
    {logo && <img className="workspace-logo-image" src={logo} alt="" onError={(event) => event.currentTarget.remove()} />}
  </span>
}

const links = [
  { label: 'Dashboard', to: '/dashboard', icon: LayoutDashboard, end: true },
  { label: 'POS', to: '/pos', icon: ShoppingCart },
  { label: 'Sales', to: '/sales', icon: CircleDollarSign },
  { label: 'Returns', to: '/returns', icon: RotateCcw },
  { label: 'Inventory', to: '/inventory', icon: Boxes },
  { label: 'Purchases', to: '/purchases', icon: ClipboardList },
  { label: 'Customers', to: '/customers', icon: Users },
  { label: 'Suppliers', to: '/suppliers', icon: Truck },
  { label: 'Expenses', to: '/expenses', icon: Wallet },
  { label: 'Payments', to: '/payments', icon: CreditCard },
  { label: 'Accounting', to: '/accounting/dashboard', icon: CircleDollarSign },
  { label: 'Reports', to: '/reports', icon: ChartNoAxesColumn },
  { label: 'Settings', to: '/settings', icon: SettingsIcon },
  { label: 'Staff management', to: '/users', icon: Users },
  { label: 'Audit logs', to: '/audit-logs', icon: ShieldCheck },
]

export default function DashboardLayout() {
  const [collapsed, setCollapsed] = useState(false)
  const [mobileOpen, setMobileOpen] = useState(false)
  const [profileOpen, setProfileOpen] = useState(false)
  const [business, setBusiness] = useState(null)
  const [online, setOnline] = useState(navigator.onLine)
  const { user, logout } = useAuth()
  const { notify } = useToast()
  const location = useLocation()
  const role = user?.role
  const isOwner = role === 'Owner'
  const isAdmin = ['Owner', 'Admin'].includes(role)
  const isInventoryManager = ['Owner', 'Admin', 'Manager', 'Inventory Manager'].includes(role)
  useEffect(() => {
    let active = true
    const loadBusiness = () => businessService.get().then((data) => { if (active) setBusiness(data) }).catch(() => {})
    loadBusiness()
    window.addEventListener('business-profile-updated', loadBusiness)
    return () => { active = false; window.removeEventListener('business-profile-updated', loadBusiness) }
  }, [])
  useEffect(() => {
    if (!user?.business_id) return undefined
    let active = true
    const sync = async () => {
      if (!navigator.onLine) return
      const result = await syncWorkspaceSales(user.business_id).catch(() => null)
      if (active && result?.synced) notify(`${result.synced} pending sale${result.synced === 1 ? '' : 's'} synced.`)
    }
    sync()
    window.addEventListener('online', sync)
    return () => { active = false; window.removeEventListener('online', sync) }
  }, [user?.business_id, notify])
  useEffect(() => {
    const update = () => setOnline(navigator.onLine)
    window.addEventListener('online', update)
    window.addEventListener('offline', update)
    return () => { window.removeEventListener('online', update); window.removeEventListener('offline', update) }
  }, [])
  const visibleLinks = links.filter(({ label }) => {
    if (label === 'Dashboard') return isAdmin
    if (['POS', 'Sales'].includes(label)) return ['Owner', 'Admin', 'Cashier'].includes(role)
    if (label === 'Customers') return ['Owner', 'Admin'].includes(role)
    if (['Purchases', 'Suppliers', 'Inventory'].includes(label)) return isInventoryManager
    if (['Expenses', 'Payments', 'Returns', 'Reports', 'Accounting'].includes(label)) return isAdmin
    if (label === 'Staff management' || label === 'Audit logs') return isOwner
    return true
  })
  const initials = user?.name?.split(/\s+/).map((part) => part[0]).slice(0, 2).join('').toUpperCase() || 'U'

  const handleLogout = () => {
    logout()
    notify('You have been signed out.')
  }

  return (
    <div className={`app-shell ${collapsed ? 'sidebar-collapsed' : ''}`}>
      <aside className={`sidebar ${mobileOpen ? 'mobile-open' : ''}`}>
        <div className="brand">
          <span className="brand-mark"><WorkspaceLogo className="brand-logo" logo={business?.logo} name={business?.business_name || user?.business_name} /></span>
          {!collapsed && <span className="brand-name">{business?.business_name || user?.business_name || 'Your business'}</span>}
          <button className="mobile-close icon-button" onClick={() => setMobileOpen(false)} aria-label="Close navigation"><X size={18} /></button>
        </div>
        <div className="workspace-switcher">
          <WorkspaceLogo className="business-avatar" logo={business?.logo} name={business?.business_name || user?.business_name} />
          {!collapsed && <><span className="workspace-name"><strong>{business?.business_name || user?.business_name || 'Your business'}</strong><small>Business workspace</small></span><ChevronDown size={15} /></>}
        </div>
        <div className="nav-label">{!collapsed && 'Workspace'}</div>
        <nav className="side-nav" aria-label="Main navigation">
          {visibleLinks.map(({ label, to, icon: Icon, end }) => (
            <NavLink key={to} to={to} end={end} title={collapsed ? label : undefined} onClick={() => setMobileOpen(false)} className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}>
              <Icon size={18} /><span>{!collapsed && label}</span>
            </NavLink>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="plan-card"><span className="plan-indicator" />{!collapsed && <div><strong>Workspace ready</strong><small>Your business is set up</small></div>}</div>
          <div className="sidebar-user">
            <span className="avatar">{initials}</span>
            {!collapsed && <div className="sidebar-user-copy"><strong>{user?.name}</strong><small>{user?.role}</small></div>}
          </div>
        </div>
      </aside>

      {mobileOpen && <button className="mobile-scrim" aria-label="Close navigation" onClick={() => setMobileOpen(false)} />}
      <main className="main-content">
        <header className="topbar">
          <div className="topbar-left">
            <button className="mobile-menu icon-button" onClick={() => setMobileOpen(true)} aria-label="Open navigation"><Menu size={20} /></button>
            <button className="collapse-button icon-button" onClick={() => setCollapsed((value) => !value)} aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}><PanelLeftClose size={18} /></button>
            <span className="topbar-workspace">{user?.business_name || 'Business workspace'}</span>
          </div>
          <div className="topbar-actions">
            <button className="icon-button notification-button" aria-label="Notifications"><Bell size={19} /><i /></button>
            <div className="profile-menu-wrap">
              <button className="profile-trigger" onClick={() => setProfileOpen((value) => !value)} aria-expanded={profileOpen}>
                <span className="avatar">{initials}</span><span className="profile-trigger-copy"><strong>{user?.name}</strong><small>{user?.role}</small></span><ChevronDown size={15} />
              </button>
              {profileOpen && <div className="profile-dropdown"><div className="dropdown-identity"><strong>{user?.name}</strong><span>{user?.email}</span></div><NavLink to="/settings" onClick={() => setProfileOpen(false)}>Account settings</NavLink><button onClick={handleLogout}>Sign out</button></div>}
            </div>
          </div>
        </header>
        <div className="page-content">{!online && location.pathname === '/dashboard' ? <OfflineDashboard /> : !online && location.pathname !== '/pos' ? <div className="panel" style={{ padding: 24 }}><span className="eyebrow">OFFLINE MODE</span><h2>This module requires an internet connection</h2><p>Inventory changes, purchases, expenses, reports, and cloud sales are unavailable offline. Your pending POS transactions remain saved on this device.</p><NavLink className="primary-button" to="/pos">Open offline POS</NavLink></div> : <Outlet />}</div>
      </main>
    </div>
  )
}
