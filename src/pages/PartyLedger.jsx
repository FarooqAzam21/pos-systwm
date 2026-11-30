import { useCallback, useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { ArrowLeft, CreditCard, Download, Printer, RotateCcw } from 'lucide-react'
import { commerceService } from '../services/commerceService'
import { formatCurrency } from '../utils/formatters'
import { getApiErrorMessage } from '../services/api'
import { useToast } from '../context/useToast'

const blankPayment = () => ({ amount: '', payment_method: 'cash', reference_number: '', notes: '', idempotency_key: crypto.randomUUID() })

export default function PartyLedger({ type }) {
  const { partyId } = useParams()
  const [statement, setStatement] = useState(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [range, setRange] = useState({ start_date: '', end_date: '' })
  const [showPayment, setShowPayment] = useState(false)
  const [payment, setPayment] = useState(blankPayment)
  const [allocations, setAllocations] = useState({})
  const [allocating, setAllocating] = useState(null)
  const [allocationAmounts, setAllocationAmounts] = useState({})
  const [allocationKey, setAllocationKey] = useState('')
  const [allocationKeys, setAllocationKeys] = useState({})
  const [adjustment, setAdjustment] = useState({ direction: 'debit', amount: '', reason: '', reference: '' })
  const [showAdjustment, setShowAdjustment] = useState(false)
  const [voucher, setVoucher] = useState(null)
  const [busy, setBusy] = useState(false)
  const { notify } = useToast()
  const load = useCallback(async () => {
    setLoading(true)
    setLoadError('')
    try {
      const data = await commerceService.getLedger(type, partyId, range)
      setStatement({
        ...data,
        transactions: Array.isArray(data?.transactions) ? data.transactions : [],
        outstanding_invoices: Array.isArray(data?.outstanding_invoices) ? data.outstanding_invoices : [],
        advances: Array.isArray(data?.advances) ? data.advances : [],
        allocation_history: Array.isArray(data?.allocation_history) ? data.allocation_history : [],
        reconciliation: data?.reconciliation || { is_reconciled: false, difference: '0' },
      })
    } catch (error) {
      const message = getApiErrorMessage(error)
      setLoadError(message)
      notify(message, 'error')
    } finally {
      setLoading(false)
    }
  }, [type, partyId, range, notify])
  useEffect(() => { load() }, [load])
  useEffect(() => {
    document.body.classList.toggle('payment-voucher-open', Boolean(voucher))
    return () => document.body.classList.remove('payment-voucher-open')
  }, [voucher])

  function exportCsv() {
    if (!statement) return
    const values = [['Date', 'Reference', 'Description', 'Debit', 'Credit', 'Balance'], ...statement.transactions.map((row) => [new Date(row.date).toLocaleString(), row.reference, row.description, row.debit, row.credit, row.balance])]
    const csv = values.map((row) => row.map((value) => `"${String(value ?? '').replaceAll('"', '""')}"`).join(',')).join('\r\n')
    const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' })); const link = document.createElement('a'); link.href = url; link.download = `${type}-ledger-${partyId}.csv`; link.click(); URL.revokeObjectURL(url)
  }
  async function submitPayment(event) {
    event.preventDefault(); setBusy(true)
    try {
      const selected = Object.entries(allocations).filter(([, amount]) => Number(amount) > 0).map(([invoice_id, amount]) => ({ invoice_id, amount }))
      const result = await commerceService.recordPartyPayment({ ...payment, party_type: type, party_id: partyId, allocations: selected })
      setVoucher(result); setShowPayment(false); setPayment(blankPayment); setAllocations({}); await load(); notify('Payment recorded.')
    } catch (error) { notify(getApiErrorMessage(error), 'error') } finally { setBusy(false) }
  }
  async function submitAllocation(event) {
    event.preventDefault(); if (!allocating) return; setBusy(true)
    try {
      const rows = Object.entries(allocationAmounts).filter(([, amount]) => Number(amount) > 0).map(([invoice_id, amount]) => ({ invoice_id, amount }))
      await commerceService.allocatePayment(allocating.payment_id, { idempotency_key: allocationKey, allocations: rows }); setAllocating(null); setAllocationAmounts({}); setAllocationKey(''); setAllocationKeys((keys) => { const next = { ...keys }; delete next[allocating.payment_id]; return next }); await load(); notify('Advance allocated to invoices.')
    } catch (error) { notify(getApiErrorMessage(error), 'error') } finally { setBusy(false) }
  }
  async function submitAdjustment(event) {
    event.preventDefault(); setBusy(true)
    try { await commerceService.createLedgerAdjustment({ ...adjustment, party_type: type, party_id: partyId }); setShowAdjustment(false); setAdjustment({ direction: 'debit', amount: '', reason: '', reference: '' }); await load(); notify('Adjustment recorded.') }
    catch (error) { notify(getApiErrorMessage(error), 'error') } finally { setBusy(false) }
  }
  async function reverseAdjustment(row) {
    if (!window.confirm('Create a reversal entry for this adjustment?')) return
    try { await commerceService.reverseLedgerAdjustment(row.adjustment_id, 'Correction reversal'); await load(); notify('Reversal recorded.') }
    catch (error) { notify(getApiErrorMessage(error), 'error') }
  }
  if (loading && !statement) return <div className="panel" role="status" style={{ minHeight: 240, display: 'grid', placeItems: 'center' }}>Loading {type} ledger…</div>
  if (!statement) return <section className="panel" role="alert" style={{ minHeight: 240, display: 'grid', placeItems: 'center', gap: 12 }}><div>{loadError || `Could not load ${type} ledger.`}</div><button className="primary-button" onClick={load}>Retry</button></section>
  return <div className="commerce-page">
    <div className="page-heading"><div><Link className="back-link" to={type === 'customer' ? `/customers/${partyId}` : '/inventory/suppliers'}><ArrowLeft size={14} />Back</Link><span className="eyebrow">ACCOUNT STATEMENT</span><h1>{statement.party_name}</h1><p>{type === 'customer' ? 'Customer ledger' : 'Supplier ledger'} · Opening {formatCurrency(statement.opening_balance)}</p></div><div className="row-actions"><button className="primary-button" onClick={() => setShowPayment(true)}><CreditCard size={15}/>Record payment</button><button className="ghost-button" onClick={() => setShowAdjustment(true)}>Adjustment</button><button className="ghost-button" onClick={() => window.print()}><Printer size={15}/>Print</button><button className="ghost-button" onClick={exportCsv}><Download size={15}/>CSV</button></div></div>
    <section className="kpi-grid commerce-kpis"><article className="kpi-card"><div className="kpi-copy"><span>Current balance</span><strong>{formatCurrency(statement.current_balance)}</strong></div></article><article className="kpi-card"><div className="kpi-copy"><span>Opening balance</span><strong>{formatCurrency(statement.opening_balance)}</strong></div></article><article className="kpi-card"><div className="kpi-copy"><span>Open invoices</span><strong>{statement.outstanding_invoices.length}</strong></div></article><article className="kpi-card"><div className="kpi-copy"><span>Available advances</span><strong>{formatCurrency(statement.advances.reduce((sum, item) => sum + Number(item.amount), 0))}</strong></div></article><article className="kpi-card"><div className="kpi-copy"><span>Reconciliation</span><strong>{statement.reconciliation.is_reconciled ? 'Balanced' : `Difference ${formatCurrency(statement.reconciliation.difference)}`}</strong></div></article></section>
    <section className="panel commerce-panel"><div className="panel-heading"><div><h2>Outstanding invoices</h2><p>Select invoices when recording a payment or allocating an advance.</p></div></div><div className="data-table"><table><thead><tr><th>Invoice</th><th>Date</th><th>Total</th><th>Outstanding</th></tr></thead><tbody>{statement.outstanding_invoices.length ? statement.outstanding_invoices.map((row) => <tr key={row.id}><td>{row.reference}</td><td>{new Date(row.date).toLocaleDateString()}</td><td>{formatCurrency(row.total)}</td><td>{formatCurrency(row.outstanding)}</td></tr>) : <tr><td colSpan="4" className="empty-cell">No outstanding invoices.</td></tr>}</tbody></table></div></section>
    <section className="panel commerce-panel"><div className="panel-heading"><div><h2>Available advances</h2><p>Unallocated payment and supplier return credits.</p></div></div><div className="data-table"><table><thead><tr><th>Date</th><th>Reference</th><th>Method</th><th>Available</th><th></th></tr></thead><tbody>{statement.advances.length ? statement.advances.map((row) => <tr key={row.payment_id || row.return_id}><td>{new Date(row.date).toLocaleDateString()}</td><td>{row.reference || row.payment_id || 'Return credit'}</td><td>{row.method || 'Supplier credit'}</td><td>{formatCurrency(row.amount)}</td><td>{row.payment_id && statement.outstanding_invoices.length > 0 && <button className="ghost-button" onClick={() => { const key = allocationKeys[row.payment_id] || crypto.randomUUID(); setAllocationKeys({ ...allocationKeys, [row.payment_id]: key }); setAllocating(row); setAllocationAmounts({}); setAllocationKey(key) }}>Allocate</button>}</td></tr>) : <tr><td colSpan="5" className="empty-cell">No available advances.</td></tr>}</tbody></table></div></section>
    <section className="panel commerce-panel"><div className="panel-heading"><div><h2>Statement</h2><p>Chronological transactions and running balance.</p></div><div className="row-actions"><label>From <input type="date" value={range.start_date} onChange={(e) => setRange({ ...range, start_date: e.target.value })}/></label><label>To <input type="date" value={range.end_date} onChange={(e) => setRange({ ...range, end_date: e.target.value })}/></label></div></div><div className="data-table"><table><thead><tr><th>Date</th><th>Reference</th><th>Description</th><th>Debit</th><th>Credit</th><th>Balance</th><th>Actions</th></tr></thead><tbody>{statement.transactions.map((row, i) => <tr key={`${row.reference}-${row.date}-${i}`}><td>{new Date(row.date).toLocaleString()}</td><td>{row.reference}</td><td>{row.description}</td><td>{formatCurrency(row.debit)}</td><td>{formatCurrency(row.credit)}</td><td>{formatCurrency(row.balance)}</td><td>{row.can_reverse && <button className="ghost-button" onClick={() => reverseAdjustment(row)}><RotateCcw size={13}/>Reverse</button>}</td></tr>)}</tbody></table></div></section>
    <section className="panel commerce-panel"><div className="panel-heading"><div><h2>Allocation history</h2><p>Payments applied to invoices.</p></div></div><div className="data-table"><table><thead><tr><th>Date</th><th>Payment</th><th>Invoice type</th><th>Invoice</th><th>Amount</th></tr></thead><tbody>{statement.allocation_history.length ? statement.allocation_history.map((row, index) => <tr key={`${row.payment_id}-${row.invoice_id}-${index}`}><td>{new Date(row.created_at).toLocaleString()}</td><td><button className="ghost-button" onClick={() => commerceService.getPaymentVoucher(row.payment_id).then(setVoucher).catch((e) => notify(getApiErrorMessage(e), 'error'))}>{row.payment_id.slice(0, 8)}</button></td><td>{row.invoice_type}</td><td>{row.invoice_id}</td><td>{formatCurrency(row.amount)}</td></tr>) : <tr><td colSpan="5" className="empty-cell">No allocations recorded.</td></tr>}</tbody></table></div></section>
    {showPayment && <div className="modal-backdrop" onClick={() => setShowPayment(false)}><div className="modal-card large" onClick={(e) => e.stopPropagation()}><div className="modal-header"><h3>Record {type} payment</h3><button className="ghost-button" onClick={() => setShowPayment(false)}>Close</button></div><form className="inventory-form" onSubmit={submitPayment}><label>Amount<input required type="number" min="0.01" step="0.01" value={payment.amount} onChange={(e) => setPayment({ ...payment, amount: e.target.value })}/></label><label>Payment method<select value={payment.payment_method} onChange={(e) => setPayment({ ...payment, payment_method: e.target.value })}><option value="cash">Cash</option><option value="card">Card</option><option value="bank_transfer">Bank transfer</option><option value="mobile_wallet">Mobile wallet</option><option value="other">Other</option></select></label><label>Reference<input value={payment.reference_number} onChange={(e) => setPayment({ ...payment, reference_number: e.target.value })}/></label><label>Notes<textarea value={payment.notes} onChange={(e) => setPayment({ ...payment, notes: e.target.value })}/></label><h4>Invoice allocations (leave blank to keep as an advance)</h4>{statement.outstanding_invoices.map((row) => <label key={row.id}>{row.reference} · due {formatCurrency(row.outstanding)}<input type="number" min="0" max={row.outstanding} step="0.01" value={allocations[row.id] || ''} onChange={(e) => setAllocations({ ...allocations, [row.id]: e.target.value })}/></label>)}<div className="modal-actions"><button type="button" className="ghost-button" onClick={() => setShowPayment(false)}>Cancel</button><button className="primary-button" disabled={busy}>{busy ? 'Saving…' : 'Save payment'}</button></div></form></div></div>}
    {allocating && <div className="modal-backdrop" onClick={() => setAllocating(null)}><div className="modal-card large" onClick={(e) => e.stopPropagation()}><div className="modal-header"><h3>Allocate advance · {formatCurrency(allocating.amount)}</h3><button className="ghost-button" onClick={() => setAllocating(null)}>Close</button></div><form className="inventory-form" onSubmit={submitAllocation}>{statement.outstanding_invoices.map((row) => <label key={row.id}>{row.reference} · due {formatCurrency(row.outstanding)}<input type="number" min="0" max={row.outstanding} step="0.01" value={allocationAmounts[row.id] || ''} onChange={(e) => setAllocationAmounts({ ...allocationAmounts, [row.id]: e.target.value })}/></label>)}<div className="modal-actions"><button className="primary-button" disabled={busy}>Apply allocation</button></div></form></div></div>}
    {showAdjustment && <div className="modal-backdrop" onClick={() => setShowAdjustment(false)}><div className="modal-card" onClick={(e) => e.stopPropagation()}><div className="modal-header"><h3>Ledger adjustment</h3><button className="ghost-button" onClick={() => setShowAdjustment(false)}>Close</button></div><form className="inventory-form" onSubmit={submitAdjustment}><label>Direction<select value={adjustment.direction} onChange={(e) => setAdjustment({ ...adjustment, direction: e.target.value })}><option value="debit">Debit</option><option value="credit">Credit</option></select></label><label>Amount<input required min="0.01" step="0.01" type="number" value={adjustment.amount} onChange={(e) => setAdjustment({ ...adjustment, amount: e.target.value })}/></label><label>Reason<input required minLength="3" value={adjustment.reason} onChange={(e) => setAdjustment({ ...adjustment, reason: e.target.value })}/></label><label>Reference<input value={adjustment.reference} onChange={(e) => setAdjustment({ ...adjustment, reference: e.target.value })}/></label><div className="modal-actions"><button className="primary-button" disabled={busy}>Record adjustment</button></div></form></div></div>}
    {voucher && <div className="modal-backdrop" onClick={() => setVoucher(null)}><div className="modal-card" onClick={(e) => e.stopPropagation()}><div id="payment-voucher"><div className="modal-header"><div><span className="eyebrow">PAYMENT VOUCHER</span><h3>{statement.party_name}</h3></div><strong>{formatCurrency(voucher.amount)}</strong></div><p>{voucher.payment_date ? new Date(voucher.payment_date).toLocaleString() : ''} · {voucher.payment_method}</p><p>Reference: {voucher.reference_number || '—'}</p><p>Allocated: {formatCurrency(voucher.allocated_amount)} · Advance: {formatCurrency(voucher.advance_amount)}</p>{voucher.notes && <p>{voucher.notes}</p>}</div><div className="modal-actions"><button className="ghost-button" onClick={() => setVoucher(null)}>Close</button><button className="primary-button" onClick={() => window.print()}><Printer size={15}/>Print voucher</button></div></div></div>}
  </div>
}
