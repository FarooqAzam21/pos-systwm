import { useEffect, useState } from 'react'
import { useAuth } from '../context/useAuth'
import { listWorkspaceRecords } from '../offline/database'
import { formatCurrency } from '../utils/formatters'

export default function OfflineDashboard() {
  const { user } = useAuth()
  const [sales, setSales] = useState([])
  const [products, setProducts] = useState([])
  useEffect(() => {
    let active = true
    Promise.all([
      listWorkspaceRecords('sales', user?.business_id),
      listWorkspaceRecords('products', user?.business_id),
    ]).then(([localSales, cachedProducts]) => {
      if (active) { setSales(localSales); setProducts(cachedProducts) }
    }).catch(() => {})
    return () => { active = false }
  }, [user?.business_id])
  const today = new Date().toISOString().slice(0, 10)
  const todaySales = sales.filter((sale) => sale.createdAt?.startsWith(today))
  const revenue = todaySales.reduce((sum, sale) => sum + Number(sale.total || 0), 0)
  const pending = sales.filter((sale) => sale.status !== 'synced')
  const lowStock = products.filter((product) => Number(product.current_stock) <= Number(product.minimum_stock || 0))
  return <div className="commerce-page"><div className="page-heading"><div><span className="eyebrow">LOCAL WORKSPACE</span><h1>Offline dashboard</h1><p>Showing records available on this device. Cloud reports need an internet connection.</p></div></div>
    <div className="kpi-grid"><article className="panel"><small>Local sales today</small><h2>{todaySales.length}</h2></article><article className="panel"><small>Local revenue today</small><h2>{formatCurrency(revenue)}</h2></article><article className="panel"><small>Pending sync</small><h2>{pending.length}</h2></article><article className="panel"><small>Cached low stock</small><h2>{lowStock.length}</h2></article></div>
    <section className="panel" style={{ marginTop: 20, padding: 18 }}><h2>Recent device transactions</h2>{sales.length ? sales.sort((a, b) => (b.createdAt || '').localeCompare(a.createdAt || '')).slice(0, 8).map((sale) => <div key={sale.id} style={{ display: 'flex', justifyContent: 'space-between', gap: 12, padding: '9px 0', borderBottom: '1px solid #edf0f5' }}><span>{sale.invoiceNumber}</span><strong>{formatCurrency(sale.total)} · {sale.status === 'synced' ? 'Synced' : sale.status === 'failed' ? 'Needs attention' : 'Pending Sync'}</strong></div>) : <p>No local transactions are stored on this device.</p>}</section>
    <section className="panel" style={{ marginTop: 16, padding: 18 }}><h2>Cached inventory</h2>{products.slice(0, 8).map((product) => <div key={product.id} style={{ display: 'flex', justifyContent: 'space-between', gap: 12, padding: '7px 0' }}><span>{product.name}</span><span>{product.current_stock} in stock{Number(product.current_stock) <= Number(product.minimum_stock || 0) ? ' · Low stock' : ''}</span></div>)}{!products.length && <p>No cached products are available yet. Open POS while online to cache the catalog.</p>}</section>
  </div>
}
