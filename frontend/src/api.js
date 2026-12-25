const API_BASE = '/api'

async function request(path, options = {}) {
  const resp = await fetch(`${API_BASE}${path}`, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  })
  if (!resp.ok) {
    let detail = `Request failed (${resp.status})`
    try {
      const body = await resp.json()
      if (body.detail) detail = body.detail
    } catch {
      // ignore json parse error
    }
    throw new Error(detail)
  }
  return resp.json()
}

export const api = {
  health: () => request('/health'),
  ask: (question, mode = 'clarify_first', conversationId = null) =>
    request('/ask', {
      method: 'POST',
      body: JSON.stringify({ question, mode, conversation_id: conversationId }),
    }),
  clarify: (conversationId, answer, optionId = null, useDefault = false) =>
    request('/clarify', {
      method: 'POST',
      body: JSON.stringify({
        conversation_id: conversationId,
        answer,
        option_id: optionId,
        use_default: useDefault,
      }),
    }),
  schema: (refresh = false) => request(`/schema?refresh=${refresh ? 'true' : 'false'}`),
  definitions: () => request('/definitions'),
  updateDefinition: (key, patch) =>
    request(`/definitions/${encodeURIComponent(key)}`, {
      method: 'PUT',
      body: JSON.stringify(patch),
    }),
  settings: () => request('/settings'),
  updateSettings: (patch) =>
    request('/settings', {
      method: 'PUT',
      body: JSON.stringify(patch),
    }),
  testConnection: () => request('/connection-test', { method: 'POST' }),
  auditLogs: (limit = 40) => request(`/audit?limit=${limit}`),
  exportCsvUrl: (conversationId) => `${API_BASE}/export/${encodeURIComponent(conversationId)}`,
}
