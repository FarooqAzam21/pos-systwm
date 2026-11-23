import api from './api'

export const aiManagerService = {
  status: async () => (await api.get('/ai-manager/status')).data,
  list: async () => (await api.get('/ai-manager/conversations')).data,
  get: async (id) => (await api.get(`/ai-manager/conversations/${id}`)).data,
  ask: async (message, conversation_id) => (await api.post('/ai-manager/chat', { message, conversation_id })).data,
  remove: async (id) => api.delete(`/ai-manager/conversations/${id}`),
  setAccess: async (id, enabled) => (await api.patch(`/ai-manager/staff/${id}/access`, { enabled })).data,
}
