import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Minus, Plus, Search, ShoppingCart, Trash2 } from 'lucide-react'
import { commerceService } from '../services/commerceService'
import { inventoryService } from '../services/inventoryService'
import { getApiErrorMessage } from '../services/api'
import { useToast } from '../context/useToast'
import { formatCurrency } from '../utils/formatters'
import { cacheWorkspaceRecords, listWorkspaceRecords, storeWorkspaceRecord } from '../offline/database'
import { syncWorkspaceSales } from '../offline/sync'
import { useAuth } from '../context/useAuth'
import ThermalReceipt from '../components/ThermalReceipt'

const currency = formatCurrency
const money = (value) => Math.round((Number(value) + Number.EPSILON) * 100) / 100

export default function POS() {
  const [query, setQuery] = useState('')
  const [debouncedQuery, setDebouncedQuery] = useState('')
  const [categoryId, setCategoryId] = useState('')
  const [products, setProducts] = useState([])
  const [categories, setCategories] = useState([])
  const [cart, setCart] = useState([])
  const [customerId, setCustomerId] = useState('')
  const [matchedCustomer, setMatchedCustomer] = useState(null)
  const [customerLookupLoading, setCustomerLookupLoading] = useState(false)
  const [newCustomer, setNewCustomer] = useState({ name: '', phone: '', email: '' })
  const [discount, setDiscount] = useState('0')
  const [tax, setTax] = useState('0')
  const [paid, setPaid] = useState('0')
  const [paymentMethod, setPaymentMethod] = useState('cash')
  const [loading, setLoading] = useState(true)
  const [checkingOut, setCheckingOut] = useState(false)
  const [online, setOnline] = useState(navigator.onLine)
  const [localSales, setLocalSales] = useState([])
  const [syncing, setSyncing] = useState(false)
  const [receiptSale, setReceiptSale] = useState(null)
  const { user } = useAuth()
  const { notify } = useToast()
  const navigate = useNavigate()

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQuery(query.trim()), 250)
    return () => window.clearTimeout(timer)
  }, [query])

  useEffect(() => {
    const onlineChange = () => setOnline(navigator.onLine)
    window.addEventListener('online', onlineChange)
    window.addEventListener('offline', onlineChange)
    return () => { window.removeEventListener('online', onlineChange); window.removeEventListener('offline', onlineChange) }
  }, [])

  const refreshLocalSales = useCallback(async () => {
    if (user?.business_id) setLocalSales(await listWorkspaceRecords('sales', user.business_id).catch(() => []))
  }, [user])

  const syncNow = useCallback(async (force = false) => {
    if (!user?.business_id) return
    setSyncing(true)
    try {
      const result = await syncWorkspaceSales(user.business_id, { force })
      await refreshLocalSales()
      const updatedSales = await listWorkspaceRecords('sales', user.business_id).catch(() => [])
      const retryAt = updatedSales.filter((sale) => sale.status === 'failed' && sale.nextRetryAt).map((sale) => Date.parse(sale.nextRetryAt)).sort((a, b) => a - b)[0]
      if (retryAt && navigator.onLine) window.setTimeout(() => syncNow(false).catch(() => {}), Math.max(1000, retryAt - Date.now()))
      if (result.failed) {
        const firstFailure = result.failures?.[0]
        const reason = firstFailure ? ` ${firstFailure.invoiceNumber || 'Sale'}: ${firstFailure.reason}` : ''
        notify(`${result.synced} sales synced; ${result.failed} need attention.${reason}`.slice(0, 260), 'error')
      }
      else if (result.synced) notify(`${result.synced} pending sale${result.synced === 1 ? '' : 's'} synced.`)
    } finally { setSyncing(false) }
  }, [notify, refreshLocalSales, user?.business_id])

  useEffect(() => {
    refreshLocalSales()
    const onUpdate = () => refreshLocalSales()
    window.addEventListener('offline-sales-updated', onUpdate)
    return () => window.removeEventListener('offline-sales-updated', onUpdate)
  }, [refreshLocalSales, user?.business_id])

  useEffect(() => {
    let active = true
    inventoryService.getCategories().then(async (categoryList) => {
      await cacheWorkspaceRecords('categories', user?.business_id, categoryList)
      if (active) {
        setCategories(categoryList)
      }
    }).catch(async (error) => {
      if (user?.business_id) setCategories(await listWorkspaceRecords('categories', user.business_id).catch(() => []))
      if (navigator.onLine) notify(getApiErrorMessage(error), 'error')
    })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [notify, user?.business_id])

  useEffect(() => {
    const phone = newCustomer.phone.trim()
    const digits = phone.replace(/\D/g, '')
    if (digits.length < 7) {
      setCustomerLookupLoading(false)
      return undefined
    }
    let active = true
    const timer = window.setTimeout(async () => {
      setCustomerLookupLoading(true)
      try {
        if (!navigator.onLine) {
          const cached = user?.business_id ? await listWorkspaceRecords('customers', user.business_id) : []
          const match = cached.find((customer) => customer.is_active && customer.phone?.replace(/\D/g, '') === digits)
          if (active && match) {
            setCustomerId(match.id)
            setMatchedCustomer(match)
            setNewCustomer((current) => ({ ...current, name: match.name }))
          }
          return
        }
        const result = await commerceService.getCustomers({ search: phone, page: 1, limit: 50 })
        await cacheWorkspaceRecords('customers', user?.business_id, result.items || [])
        const match = (result.items || []).find((customer) => (
          customer.is_active && customer.phone?.replace(/\D/g, '') === digits
        ))
        if (active && match) {
          setCustomerId(match.id)
          setMatchedCustomer(match)
          setNewCustomer((current) => ({ ...current, name: match.name }))
        }
      } catch {
        // A lookup failure must not block a new sale; checkout will report any save error.
      } finally {
        if (active) setCustomerLookupLoading(false)
      }
    }, 350)
    return () => {
      active = false
      window.clearTimeout(timer)
    }
  }, [newCustomer.phone, user?.business_id])

  useEffect(() => {
    let active = true
    inventoryService.getProducts({ search: debouncedQuery, category_id: categoryId || undefined, active_only: true, limit: 200 })
      .then(async (data) => {
        const pendingSales = user?.business_id ? await listWorkspaceRecords('sales', user.business_id).catch(() => []) : []
        const reserved = new Map()
        for (const sale of pendingSales.filter((entry) => ['pending', 'syncing', 'failed'].includes(entry.status))) {
          for (const item of sale.payload?.items || []) reserved.set(item.product_id, (reserved.get(item.product_id) || 0) + Number(item.quantity))
        }
        const items = (data.items || []).filter((product) => product.is_active).map((product) => ({
          ...product,
          current_stock: Math.max(0, Number(product.current_stock) - (reserved.get(product.id) || 0)),
        }))
        if (active) setProducts(items)
        // IndexedDB is only an offline convenience. A cache/quota/private-mode
        // error must not discard a product list that the API already returned.
        if (user?.business_id) cacheWorkspaceRecords('products', user.business_id, items).catch(() => {})
      })
      .catch(async (error) => {
        if (!active) return
        const cached = user?.business_id ? await listWorkspaceRecords('products', user.business_id).catch(() => []) : []
        const term = debouncedQuery.toLowerCase()
        setProducts(cached.filter((product) => product.is_active && (!categoryId || product.category_id === categoryId) && (!term || [product.name, product.sku, product.barcode].some((value) => value?.toLowerCase().includes(term)))))
        if (navigator.onLine) notify(getApiErrorMessage(error), 'error')
      })
    return () => { active = false }
  }, [debouncedQuery, categoryId, notify, online, user?.business_id])

  const subtotal = useMemo(() => money(cart.reduce((sum, item) => sum + money(Number(item.product.selling_price) * item.quantity), 0)), [cart])
  const lineDiscounts = useMemo(() => money(cart.reduce((sum, item) => sum + money(item.discount || 0), 0)), [cart])
  const lineTaxes = useMemo(() => money(cart.reduce((sum, item) => sum + money(item.tax || 0), 0)), [cart])
  const totalDiscount = money(Number(discount || 0) + lineDiscounts)
  const totalTax = money(Number(tax || 0) + lineTaxes)
  const total = Math.max(0, money(subtotal - totalDiscount + totalTax))

  function addProduct(product) {
    if (Number(product.current_stock) <= 0) {
      notify(`${product.name} is out of stock.`, 'error')
      return
    }
    const found = cart.find((item) => item.product.id === product.id)
    if (found && found.quantity + 1 > Number(product.current_stock)) {
      notify(`Only ${product.current_stock} units of ${product.name} are available.`, 'error')
      return
    }
    setCart((items) => found
      ? items.map((item) => item.product.id === product.id ? { ...item, quantity: item.quantity + 1 } : item)
      : [...items, { product, quantity: 1, discount: '0', tax: '0' }])
  }

  function setQuantity(productId, next) {
    const product = cart.find((item) => item.product.id === productId)?.product
    if (!product) return
    if (next <= 0) {
      setCart((items) => items.filter((item) => item.product.id !== productId))
      return
    }
    if (next > Number(product.current_stock)) {
      notify(`Only ${product.current_stock} units of ${product.name} are available.`, 'error')
      return
    }
    setCart((items) => items.map((item) => item.product.id === productId ? { ...item, quantity: next } : item))
  }

  async function checkout(event) {
    event.preventDefault()
    if (cart.length === 0) {
      notify('Add at least one product to the cart.', 'error')
      return
    }
    setCheckingOut(true)
    try {
      if (user?.role === 'Cashier' && (Number(discount) > 0 || cart.some((item) => Number(item.discount) > 0))) {
        throw new Error('Cashier permissions do not allow discounts.')
      }
      const transactionId = crypto.randomUUID()
      const payload = {
        client_transaction_id: transactionId,
        customer_id: customerId || null,
        new_customer: customerId ? null : {
          name: newCustomer.name.trim(),
          phone: newCustomer.phone.trim() || null,
          email: newCustomer.email.trim() || null,
        },
        discount,
        tax,
        paid_amount: paid,
        payment_method: paymentMethod,
        items: cart.map(({ product, quantity, discount: lineDiscount, tax: lineTax }) => ({
          product_id: product.id,
          quantity,
          discount: lineDiscount,
          tax: lineTax,
          expected_unit_price: product.selling_price,
        })),
      }
      let sale
      if (navigator.onLine) {
        try { sale = await commerceService.createSale(payload) }
        catch (error) {
          if ((error.response && error.response.status < 500) || !user?.business_id) throw error
          sale = null
        }
      }
      if (!sale) {
        if (paymentMethod !== 'cash' || Number(paid) < total) throw new Error('Offline checkout supports fully paid cash sales only.')
        const offlineSale = {
          id: transactionId, workspaceId: user.business_id, userId: user.id,
          createdAt: new Date().toISOString(), status: 'pending', payload,
          invoiceNumber: `OFF-${transactionId.slice(0, 8).toUpperCase()}`,
          total, subtotal, discount: totalDiscount, tax: totalTax,
          offline_pending: true,
          items: cart.map(({ product, quantity, discount: lineDiscount, tax: lineTax }) => ({
            id: `${transactionId}-${product.id}`,
            product_id: product.id, product_name: product.name, sku: product.sku,
            quantity, unit_price: product.selling_price, unit_cost: product.cost_price,
            discount: lineDiscount, tax: lineTax,
            line_total: money(Number(product.selling_price) * quantity - Number(lineDiscount || 0) + Number(lineTax || 0)),
          })),
        }
        await storeWorkspaceRecord('sales', user.business_id, offlineSale)
        for (const { product, quantity } of cart) {
          await storeWorkspaceRecord('products', user.business_id, { ...product, current_stock: Number(product.current_stock) - quantity })
        }
        setProducts((current) => current.map((product) => {
          const item = cart.find((line) => line.product.id === product.id)
          return item ? { ...product, current_stock: Number(product.current_stock) - item.quantity } : product
        }))
        setReceiptSale({ ...offlineSale, sale_date: offlineSale.createdAt, customer_name: newCustomer.name, customer_phone: newCustomer.phone, cashier_name: user.name, paid_amount: total, outstanding_amount: 0, payments: [{ id: transactionId, payment_method: 'cash', amount: total }], returns: [] })
        await refreshLocalSales()
        notify('Sale saved on this device. Pending Sync.', 'success')
      } else notify(`Sale ${sale.invoice_number} completed.`)
      setCart([])
      setCustomerId('')
      setMatchedCustomer(null)
      setNewCustomer({ name: '', phone: '', email: '' })
      setDiscount('0')
      setTax('0')
      setPaid('0')
      if (sale) navigate(`/sales/${sale.id}`)
    } catch (error) {
      notify(error.response ? getApiErrorMessage(error) : (error.message || 'Could not safely save this sale locally.'), 'error')
    } finally {
      setCheckingOut(false)
    }
  }

  if (loading) return <div className="panel skeleton" style={{ minHeight: 360 }} />
  return (
    <div className="commerce-page pos-page">
      <div className="page-heading"><div><span className="eyebrow">POINT OF SALE</span><h1>New sale</h1><p>Search by product name, SKU, or barcode and add items to the cart.</p></div></div>
      <div className="panel" style={{ marginBottom: 16, padding: '12px 16px', display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, borderColor: online ? '#cfe8dc' : '#f2d7a2' }}><div><strong>{online ? 'Online' : 'Offline mode'}</strong><div className="muted">{online ? 'Cloud catalog and checkout available.' : 'Using cached inventory. Stock may be stale; offline sales are cash only.'}</div><small>{localSales.filter((sale) => sale.status !== 'synced').length} pending · {localSales.filter((sale) => sale.status === 'failed').length} need attention</small></div><button type="button" className="secondary-button" disabled={!online || syncing || !localSales.some((sale) => sale.status !== 'synced')} onClick={() => syncNow(true)}>{syncing ? 'Syncing…' : 'Sync sales'}</button></div>
      {localSales.length > 0 && <section className="panel" style={{ marginBottom: 16, padding: '12px 16px' }}><strong>Recent device transactions</strong><div style={{ display: 'grid', gap: 6, marginTop: 8 }}>{localSales.sort((a, b) => b.createdAt.localeCompare(a.createdAt)).slice(0, 5).map((sale) => <div key={sale.id} style={{ display: 'flex', justifyContent: 'space-between', gap: 10 }}><span>{sale.invoiceNumber} · {currency(sale.total)}</span><span>{sale.status === 'synced' ? 'Synced' : sale.status === 'failed' ? `Needs attention: ${sale.error}` : 'Pending Sync'}</span></div>)}</div></section>}
      {receiptSale && <section className="thermal-preview-section panel" style={{ marginBottom: 16, padding: 16 }}><div className="thermal-preview-heading"><div><strong>Offline receipt · Pending Sync</strong></div><button type="button" className="secondary-button" onClick={() => window.print()}>Print 80mm receipt</button></div><div className="thermal-preview"><ThermalReceipt sale={receiptSale} business={null} cashierName={user?.name} amount={currency} /></div></section>}
      <div className="pos-layout">
        <section className="panel pos-catalog">
          <div className="pos-search-row"><div className="search-input"><Search size={15} /><input autoFocus value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search product, SKU, barcode…" /></div>
            <select className="filter-select" value={categoryId} onChange={(event) => setCategoryId(event.target.value)}><option value="">All categories</option>{categories.map((category) => <option key={category.id} value={category.id}>{category.name}</option>)}</select>
          </div>
          <div className="pos-product-grid">{products.length === 0 ? <div className="commerce-empty">No active products found. Add inventory before selling.</div> : products.map((product) => {
            const stock = Number(product.current_stock)
            return <button type="button" key={product.id} className="pos-product-card" disabled={stock <= 0} onClick={() => addProduct(product)}>
              <span className="pos-product-title">{product.name}</span><small>{product.sku}{product.barcode ? ` · ${product.barcode}` : ''}</small>
              <strong>{currency(product.selling_price)}</strong><span className={stock > 0 ? 'stock-available' : 'stock-empty'}>{stock > 0 ? `${product.current_stock} in stock` : 'Out of stock'}</span>
            </button>
          })}</div>
          {!online && <small style={{ display: 'block', padding: 12 }}>Showing last cached stock. Confirm availability before completing sales.</small>}
        </section>
        <form className="panel pos-cart" onSubmit={checkout}>
          <div className="pos-cart-heading"><div><h2><ShoppingCart size={17} />Cart</h2><span>{cart.reduce((sum, item) => sum + item.quantity, 0)} items</span></div><button type="button" className="ghost-button" disabled={!cart.length} onClick={() => setCart([])}>Clear</button></div>
          <div className="pos-cart-items">{cart.length === 0 ? <div className="commerce-empty">Select a product to begin a sale.</div> : cart.map(({ product, quantity, discount: lineDiscount, tax: lineTax }) => <div className="pos-cart-item" key={product.id}>
            <div className="pos-cart-product"><strong>{product.name}</strong><small>{currency(product.selling_price)} each · {product.current_stock} available</small>
              <div className="pos-line-adjustments">
                <label>Discount<input aria-label={`Discount for ${product.name}`} type="number" min="0" step="0.01" value={lineDiscount} onChange={(event) => setCart((items) => items.map((item) => item.product.id === product.id ? { ...item, discount: event.target.value } : item))} /></label>
                <label>Tax<input aria-label={`Tax for ${product.name}`} type="number" min="0" step="0.01" value={lineTax} onChange={(event) => setCart((items) => items.map((item) => item.product.id === product.id ? { ...item, tax: event.target.value } : item))} /></label>
              </div>
            </div>
            <div className="quantity-control"><button type="button" aria-label="Decrease quantity" onClick={() => setQuantity(product.id, quantity - 1)}><Minus size={13} /></button><input aria-label={`Quantity for ${product.name}`} type="number" min="0.01" max={product.current_stock} step="0.01" value={quantity} onChange={(event) => setQuantity(product.id, Number(event.target.value))} /><button type="button" aria-label="Increase quantity" onClick={() => setQuantity(product.id, quantity + 1)}><Plus size={13} /></button></div>
            <strong>{currency(Number(product.selling_price) * quantity - Number(lineDiscount || 0) + Number(lineTax || 0))}</strong><button type="button" className="icon-button-inline danger" aria-label={`Remove ${product.name}`} onClick={() => setQuantity(product.id, 0)}><Trash2 size={14} /></button>
          </div>)}</div>
          <div className="pos-checkout-fields">
            <div className="pos-new-customer-fields">
              <label>Customer name *<input required minLength="1" maxLength="160" autoComplete="name" value={newCustomer.name} readOnly={Boolean(matchedCustomer)} onChange={(event) => setNewCustomer({ ...newCustomer, name: event.target.value })} placeholder="Full name" /></label>
              <label>Phone number *<input required type="tel" inputMode="numeric" minLength="7" maxLength="11" autoComplete="tel" value={newCustomer.phone} onChange={(event) => { setCustomerId(''); setMatchedCustomer(null); setNewCustomer((current) => ({ ...current, name: matchedCustomer ? '' : current.name, phone: event.target.value })) }} placeholder="Enter up to 11 digits" />{customerLookupLoading && <small>Checking customer…</small>}</label>
              <label>Email (optional)<input type="email" maxLength="320" autoComplete="email" value={newCustomer.email} onChange={(event) => setNewCustomer({ ...newCustomer, email: event.target.value })} placeholder="Email address" /></label>
              {matchedCustomer && <p className="pos-customer-match">Returning customer found: <strong>{matchedCustomer.name}</strong>. This sale will be saved to their existing customer record.</p>}
            </div>
            <div className="pos-small-fields">
              <label>Order discount<input type="number" min="0" step="0.01" max={Math.max(0, subtotal - lineDiscounts)} value={discount} onChange={(event) => setDiscount(event.target.value)} /></label>
              <label>Tax<input type="number" min="0" step="0.01" value={tax} onChange={(event) => setTax(event.target.value)} /></label>
            </div>
            <div className="pos-small-fields">
              <label>Paid now<input type="number" min="0" step="0.01" max={total} value={paid} onChange={(event) => setPaid(event.target.value)} /></label>
              <label>Payment method<select value={paymentMethod} onChange={(event) => setPaymentMethod(event.target.value)}><option value="cash">Cash</option><option value="card">Card</option><option value="bank_transfer">Bank transfer</option><option value="mobile_wallet">Mobile wallet</option><option value="other">Other</option></select></label>
            </div>
          </div>
          {!online && user?.role === 'Cashier' && <small>Cashier permissions do not allow discounts. Offline discounted sales are blocked.</small>}
          <div className="pos-totals"><div><span>Subtotal</span><strong>{currency(subtotal)}</strong></div><div><span>Discount</span><strong>−{currency(totalDiscount)}</strong></div><div><span>Tax</span><strong>{currency(totalTax)}</strong></div><div className="pos-grand-total"><span>Total due</span><strong>{currency(total)}</strong></div><div><span>Balance due</span><strong>{currency(Math.max(0, total - Number(paid || 0)))}</strong></div></div>
          <button className="primary-button pos-checkout-button" disabled={checkingOut || cart.length === 0}>{checkingOut ? 'Processing…' : 'Complete sale'}</button>
        </form>
      </div>
    </div>
  )
}
