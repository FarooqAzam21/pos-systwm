import { commerceService } from '../services/commerceService'
import { listWorkspaceRecords, storeWorkspaceRecord } from './database'

export async function syncWorkspaceSales(workspaceId, { force = false } = {}) {
  if (!workspaceId || !navigator.onLine) return { synced: 0, failed: 0 }
  let sales = await listWorkspaceRecords('sales', workspaceId)
  for (const sale of sales.filter((item) => item.status === 'syncing')) {
    await storeWorkspaceRecord('sales', workspaceId, { ...sale, status: 'pending' })
  }
  sales = await listWorkspaceRecords('sales', workspaceId)
  let synced = 0
  let failed = 0
  const failures = []
  for (const sale of sales.filter((item) => item.status === 'pending' || (item.status === 'failed' && force) || (item.status === 'failed' && item.retryable && item.nextRetryAt && Date.parse(item.nextRetryAt) <= Date.now()))) {
    await storeWorkspaceRecord('sales', workspaceId, { ...sale, status: 'syncing', lastAttemptAt: new Date().toISOString() })
    try {
      const result = await commerceService.createSale({
        ...sale.payload,
        client_transaction_id: sale.id,
      })
      await storeWorkspaceRecord('sales', workspaceId, { ...sale, status: 'synced', serverSaleId: result.id, invoiceNumber: result.invoice_number, syncedAt: new Date().toISOString(), error: null })
      synced += 1
    } catch (error) {
      const retryable = !error.response || error.response.status >= 500
      const detail = error.response?.data?.detail
      const reason = Array.isArray(detail)
        ? detail.map((item) => `${item.loc?.at(-1) || 'Field'}: ${item.msg}`).join('; ')
        : typeof detail === 'string' ? detail : error.message || 'Sync failed'
      const retryCount = (sale.retryCount || 0) + (retryable ? 1 : 0)
      const delay = Math.min(60_000 * (2 ** Math.max(0, retryCount - 1)), 6 * 60 * 60 * 1000)
      await storeWorkspaceRecord('sales', workspaceId, {
        ...sale, status: 'failed', retryCount, retryable,
        nextRetryAt: retryable ? new Date(Date.now() + delay).toISOString() : null,
        error: reason,
      })
      failures.push({ invoiceNumber: sale.invoiceNumber, reason, status: error.response?.status || null })
      failed += 1
      if (!error.response || error.response.status >= 500) break
    }
  }
  const result = { synced, failed, failures }
  window.dispatchEvent(new CustomEvent('offline-sales-updated', { detail: result }))
  return result
}
