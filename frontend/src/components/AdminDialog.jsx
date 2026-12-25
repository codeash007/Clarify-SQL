import React, { useEffect, useRef, useState } from 'react'
import { X, Lock, CheckCircle2, RefreshCw, AlertTriangle } from 'lucide-react'
import { api } from '../api.js'

export default function AdminDialog({ open, initialTab = 'settings', onClose, onSettingsChanged, theme, onThemeChange }) {
  const dialogRef = useRef(null)
  const [tab, setTab] = useState(initialTab)
  const [settings, setSettings] = useState(null)
  const [schema, setSchema] = useState(null)
  const [defs, setDefs] = useState([])
  const [audit, setAudit] = useState([])
  const [connResult, setConnResult] = useState(null)
  const [msg, setMsg] = useState('')
  const [err, setErr] = useState('')

  useEffect(() => {
    setTab(initialTab)
  }, [initialTab])

  useEffect(() => {
    const el = dialogRef.current
    if (!el) return
    if (open && !el.open) {
      el.showModal()
      loadAll()
    } else if (!open && el.open) {
      el.close()
    }
  }, [open])

  async function loadAll(refreshSchema = false) {
    setErr('')
    try {
      const [s, sc, d, a] = await Promise.all([
        api.settings(),
        api.schema(refreshSchema),
        api.definitions(),
        api.auditLogs(40),
      ])
      setSettings(s)
      setSchema(sc)
      setDefs(d)
      setAudit(a)
    } catch (e) {
      setErr(e.message)
    }
  }

  async function handleProviderChange(provider) {
    setErr('')
    setMsg('')
    try {
      const updated = await api.updateSettings({ llm_provider: provider })
      setSettings(updated)
      setMsg(`Switched active provider to ${provider}.`)
      onSettingsChanged?.()
    } catch (e) {
      setErr(e.message)
    }
  }

  async function handleToggleDef(def) {
    setErr('')
    try {
      const updated = await api.updateDefinition(def.definition_key, { active: !def.active })
      setDefs((prev) => prev.map((d) => (d.definition_key === updated.definition_key ? updated : d)))
    } catch (e) {
      setErr(e.message)
    }
  }

  async function handleTestConnection() {
    setConnResult(null)
    try {
      const res = await api.testConnection()
      setConnResult(res)
    } catch (e) {
      setConnResult({ ok: false, error: e.message })
    }
  }

  return (
    <dialog
      ref={dialogRef}
      className="admin-dialog"
      aria-labelledby="admin-dialog-title"
      closedby="any"
      onClose={() => {
        if (dialogRef.current) dialogRef.current.returnValue = ''
        onClose()
      }}
    >
      <div className="dialog-head">
        <h1 id="admin-dialog-title">Workspace Controls &amp; Governance</h1>
        <button type="button" className="btn" onClick={onClose} aria-label="Close modal">
          <X size={16} />
        </button>
      </div>

      <div className="dialog-tabs" role="tablist">
        <button role="tab" aria-selected={tab === 'settings'} className={`dialog-tab ${tab === 'settings' ? 'active' : ''}`} onClick={() => setTab('settings')}>
          Settings &amp; Providers
        </button>
        <button role="tab" aria-selected={tab === 'definitions'} className={`dialog-tab ${tab === 'definitions' ? 'active' : ''}`} onClick={() => setTab('definitions')}>
          Business Definitions
        </button>
        <button role="tab" aria-selected={tab === 'schema'} className={`dialog-tab ${tab === 'schema' ? 'active' : ''}`} onClick={() => setTab('schema')}>
          Schema Explorer
        </button>
        <button role="tab" aria-selected={tab === 'audit'} className={`dialog-tab ${tab === 'audit' ? 'active' : ''}`} onClick={() => setTab('audit')}>
          Audit Log
        </button>
      </div>

      <div className="dialog-body">
        {err && <div className="status-pill err" style={{ borderRadius: '8px', padding: '8px 12px', whiteSpace: 'normal' }}><AlertTriangle size={14} /> {err}</div>}
        {msg && <div className="status-pill ok" style={{ borderRadius: '8px', padding: '8px 12px', whiteSpace: 'normal' }}><CheckCircle2 size={14} /> {msg}</div>}

        {tab === 'settings' && settings && (
          <>
            <div className="setting-row">
              <div>
                <strong>Appearance theme</strong>
                <span>Follows OS preference by default, or override here.</span>
              </div>
              <select
                value={theme}
                onChange={(e) => onThemeChange(e.target.value)}
                style={{ padding: '6px 10px', borderRadius: '6px', border: '1px solid var(--border)', background: 'var(--bg-surface)' }}
              >
                <option value="system">System</option>
                <option value="light">Light</option>
                <option value="dark">Dark</option>
              </select>
            </div>

            <div className="setting-row">
              <div>
                <strong>LLM Provider Adapter</strong>
                <span>Mock runs offline at zero cost. Add keys in <code>.env</code> to enable Gemini, OpenAI, or Groq.</span>
              </div>
              <select
                value={settings.llm_provider}
                onChange={(e) => handleProviderChange(e.target.value)}
                style={{ padding: '6px 10px', borderRadius: '6px', border: '1px solid var(--border)', background: 'var(--bg-surface)' }}
              >
                {Object.entries(settings.providers).map(([name, info]) => (
                  <option key={name} value={name} disabled={!info.configured}>
                    {name} ({info.model}){info.configured ? '' : ' — key missing'}
                  </option>
                ))}
              </select>
            </div>

            <div className="setting-row">
              <div>
                <strong>Database Connection ({settings.db_backend.toUpperCase()})</strong>
                <span>
                  {settings.is_demo_data ? 'Read-only synthetic SQLite demo mirror' : 'PostgreSQL read-only role'} · Row cap: {settings.db_max_rows} · Timeout: {settings.db_statement_timeout_seconds}s
                </span>
              </div>
              <button type="button" className="btn" onClick={handleTestConnection}>
                Test connection
              </button>
            </div>

            {connResult && (
              <div className={`status-pill ${connResult.ok ? 'ok' : 'err'}`} style={{ borderRadius: '8px', padding: '8px 12px' }}>
                {connResult.ok
                  ? `Connected (${connResult.backend}, read-only verified in ${connResult.latency_ms} ms)`
                  : `Connection failed: ${connResult.error}`}
              </div>
            )}

            <div className="setting-row">
              <div>
                <strong>Restricted PII Columns</strong>
                <span>Blocked from LLM prompts and SQL validation by default.</span>
              </div>
              <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
                {settings.sensitive_columns.map((c) => (
                  <span key={c} className="badge pii"><Lock size={10} /> {c}</span>
                ))}
              </div>
            </div>
          </>
        )}

        {tab === 'definitions' && (
          <>
            <p style={{ margin: 0, fontSize: '12.5px', color: 'var(--text-secondary)' }}>
              When a business definition is <strong>active</strong>, the Clarification Engine uses it instead of asking.
              Try toggling <em>Lost customer</em> ON, then ask “Show me our lost customers.”
            </p>
            {defs.map((d) => (
              <div key={d.definition_key} className="def-card">
                <div>
                  <strong style={{ fontSize: '13.5px' }}>{d.display_name}</strong>
                  <span className="badge" style={{ marginLeft: '8px' }}>{d.definition_key}</span>
                  <p style={{ margin: '4px 0 0', fontSize: '12px', color: 'var(--text-secondary)' }}>{d.description}</p>
                </div>
                <button
                  type="button"
                  className={`btn ${d.active ? 'primary' : 'subtle'}`}
                  onClick={() => handleToggleDef(d)}
                >
                  {d.active ? 'Active' : 'Paused (Clarify)'}
                </button>
              </div>
            ))}
          </>
        )}

        {tab === 'schema' && schema && (
          <>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <span style={{ fontSize: '12px', color: 'var(--text-secondary)' }}>
                {schema.tables.length} approved tables · {schema.is_demo_data ? 'Synthetic demo data' : 'Live PostgreSQL'}
              </span>
              <button type="button" className="btn" onClick={() => loadAll(true)}>
                <RefreshCw size={13} /> Refresh schema
              </button>
            </div>
            {schema.tables.map((t) => (
              <div key={t.name} className="schema-table-card">
                <div className="schema-table-head">
                  <strong>{t.name}</strong>
                  <span style={{ fontSize: '11.5px', color: 'var(--text-muted)' }}>{t.row_count != null ? `${t.row_count} rows` : t.schema_name}</span>
                </div>
                {t.columns.map((c) => (
                  <div key={c.name} className="schema-col-row">
                    <div>
                      <code style={{ fontFamily: 'var(--font-mono)', fontWeight: 600 }}>{c.name}</code>{' '}
                      <span style={{ color: 'var(--text-muted)', fontSize: '11.5px' }}>{c.data_type}</span>
                      {c.is_primary_key && <span className="badge pk" style={{ marginLeft: '6px' }}>PK</span>}
                      {c.is_foreign_key && <span className="badge" style={{ marginLeft: '6px' }}>FK → {c.references}</span>}
                      {c.sensitive && <span className="badge pii" style={{ marginLeft: '6px' }}><Lock size={10} /> PII Blocked</span>}
                    </div>
                    <span style={{ fontSize: '11.5px', color: 'var(--text-secondary)', textAlign: 'right', maxWidth: '52%', lineHeight: 1.35 }}>
                      {c.sample_values?.length > 0 ? c.sample_values.join(', ') : c.description}
                    </span>
                  </div>
                ))}
              </div>
            ))}
          </>
        )}

        {tab === 'audit' && (
          <div className="table-wrapper" tabIndex={0} role="region" aria-label="Redacted query audit log" style={{ marginTop: 0 }}>
            <table className="data-table">
              <caption>Recent query audit records</caption>
              <thead>
                <tr>
                  <th>Time</th>
                  <th>State</th>
                  <th>Question</th>
                  <th>Provider</th>
                  <th>SQL Hash</th>
                  <th>Rows</th>
                  <th>ms</th>
                </tr>
              </thead>
              <tbody>
                {audit.length === 0 ? (
                  <tr><td colSpan={7} style={{ color: 'var(--text-muted)', textAlign: 'center', padding: '18px' }}>No queries recorded yet.</td></tr>
                ) : (
                  audit.map((a) => (
                    <tr key={a.id}>
                      <td>{new Date(a.created_at).toLocaleTimeString()}</td>
                      <td><span className="badge">{a.state}</span></td>
                      <td style={{ maxWidth: '240px', overflow: 'hidden', textOverflow: 'ellipsis' }}>{a.question}</td>
                      <td>{a.provider_used}</td>
                      <td><code>{a.sql_hash || '—'}</code></td>
                      <td>{a.row_count ?? '—'}</td>
                      <td>{a.execution_ms != null ? a.execution_ms.toFixed(1) : '—'}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </dialog>
  )
}
