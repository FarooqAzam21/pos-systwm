const DB_NAME = 'orvion-pos-offline'
const DB_VERSION = 1

let databasePromise
export function openOfflineDatabase() {
  if (!('indexedDB' in window)) return Promise.reject(new Error('Persistent offline storage is unavailable'))
  if (!databasePromise) databasePromise = new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, DB_VERSION)
    request.onupgradeneeded = () => {
      const db = request.result
      for (const name of ['products', 'categories', 'customers', 'sales', 'meta']) {
        if (!db.objectStoreNames.contains(name)) {
          const store = db.createObjectStore(name, { keyPath: name === 'meta' ? 'key' : 'id' })
          if (name === 'sales') store.createIndex('status', 'status')
        }
      }
    }
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error || new Error('Could not open offline storage'))
    request.onblocked = () => reject(new Error('Offline storage upgrade is blocked by another tab'))
  })
  return databasePromise
}

export async function storeOffline(store, value) {
  const db = await openOfflineDatabase()
  return new Promise((resolve, reject) => {
    const transaction = db.transaction(store, 'readwrite')
    transaction.objectStore(store).put(value)
    transaction.oncomplete = () => resolve(value)
    transaction.onerror = () => reject(transaction.error || new Error('Could not save offline data'))
    transaction.onabort = () => reject(transaction.error || new Error('Offline save was interrupted'))
  })
}

export async function listOffline(store) {
  const db = await openOfflineDatabase()
  return new Promise((resolve, reject) => {
    const request = db.transaction(store).objectStore(store).getAll()
    request.onsuccess = () => resolve(request.result || [])
    request.onerror = () => reject(request.error)
  })
}

export async function getOffline(store, id) {
  const db = await openOfflineDatabase()
  return new Promise((resolve, reject) => {
    const request = db.transaction(store).objectStore(store).get(id)
    request.onsuccess = () => resolve(request.result || null)
    request.onerror = () => reject(request.error)
  })
}

export async function deleteOffline(store, id) {
  const db = await openOfflineDatabase()
  return new Promise((resolve, reject) => {
    const transaction = db.transaction(store, 'readwrite')
    transaction.objectStore(store).delete(id)
    transaction.oncomplete = resolve
    transaction.onerror = () => reject(transaction.error)
  })
}

export async function setOfflineMeta(key, value) { return storeOffline('meta', { key, value }) }
export async function getOfflineMeta(key) { return (await getOffline('meta', key))?.value ?? null }

export async function cacheWorkspaceRecords(store, workspaceId, records) {
  if (!workspaceId) return
  for (const record of records) {
    await storeOffline(store, { ...record, id: `${workspaceId}:${record.id}`, entityId: record.id, workspaceId })
  }
}

export async function storeWorkspaceRecord(store, workspaceId, record) {
  if (!workspaceId) throw new Error('Workspace information is required for offline storage')
  return storeOffline(store, { ...record, id: `${workspaceId}:${record.id}`, entityId: record.id, workspaceId })
}

export async function listWorkspaceRecords(store, workspaceId) {
  const records = await listOffline(store)
  return records.filter((record) => record.workspaceId === workspaceId).map(({ entityId, ...record }) => ({ ...record, id: entityId || record.id }))
}
