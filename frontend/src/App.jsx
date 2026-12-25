import React, { useEffect, useRef, useState } from 'react'
import {
  Database,
  Send,
  Plus,
  Settings,
  BookOpen,
  ShieldCheck,
  MessageSquare,
  Menu,
  Sparkles,
  History,
} from 'lucide-react'
import { api } from './api.js'
import TurnCard from './components/TurnCard.jsx'
import AdminDialog from './components/AdminDialog.jsx'

const FEATURED_STARTERS = [
  { tag: 'Clear', cls: '', q: 'How many orders were placed last month?' },
  { tag: 'Ambiguous · Demo', cls: 'ambig', q: 'Show me our lost customers.' },
  { tag: 'Ambiguous · Demo', cls: 'ambig', q: 'Who are our best customers?' },
  { tag: 'Trend', cls: '', q: 'Compare monthly order count for the last six months.' },
  { tag: 'Transparency', cls: '', q: 'How many new customers signed up last month?' },
  { tag: 'Payments', cls: '', q: 'Show payment success and failure counts by month.' },
  { tag: 'Unsupported', cls: 'unsupp', q: 'Which customers are most likely to leave next month?' },
]

export default function App() {
  const [health, setHealth] = useState(null)
  const [turns, setTurns] = useState([])
  const [historyItems, setHistoryItems] = useState([])
  const [question, setQuestion] = useState('')
  const [inputErr, setInputErr] = useState('')
  const [mode, setMode] = useState('clarify_first')
  const [busy, setBusy] = useState(false)
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [dialogOpen, setDialogOpen] = useState(false)
  const [dialogTab, setDialogTab] = useState('settings')
  const [theme, setTheme] = useState(() => localStorage.getItem('clarifysql-theme') || 'system')
  const feedEndRef = useRef(null)

  useEffect(() => {
    refreshHealth()
  }, [])

  useEffect(() => {
    const root = document.documentElement
    if (theme === 'system') root.removeAttribute('data-theme')
    else root.setAttribute('data-theme', theme)
    localStorage.setItem('clarifysql-theme', theme)
  }, [theme])

  useEffect(() => {
    feedEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [turns, busy])

  async function refreshHealth() {
    try {
      const data = await api.health()
      setHealth(data)
    } catch {
      setHealth({ status: 'offline', db: { ok: false, backend: 'offline' }, is_demo_data: true, llm_provider: 'mock' })
    }
  }

  function openDialog(tab) {
    setDialogTab(tab)
    setDialogOpen(true)
    setSidebarOpen(false)
  }

  async function submitQuestion(qText) {
    const trimmed = qText.trim()
    if (!trimmed) {
      setInputErr('Please enter a business question in plain English before submitting.')
      return
    }
    setInputErr('')
    setQuestion('')
    setSidebarOpen(false)
    setBusy(true)
    try {
      const resp = await api.ask(trimmed, mode)
      setTurns((prev) => [...prev, resp])
      setHistoryItems((prev) => [
        { id: resp.request_id, question: trimmed, state: resp.state },
        ...prev.filter((h) => h.question !== trimmed).slice(0, 14),
      ])
    } catch (e) {
      setTurns((prev) => [
        ...prev,
        {
          request_id: `err-${Date.now()}`,
          conversation_id: `err-${Date.now()}`,
          state: 'FAILED',
          original_question: trimmed,
          error_message: e.message || 'Unable to reach the backend server.',
          state_history: [{ state: 'FAILED', label: 'Network error' }],
        },
      ])
    } finally {
      setBusy(false)
    }
  }

  async function handleClarify(conversationId, answer, optionId, useDefault) {
    setBusy(true)
    try {
      const resp = await api.clarify(conversationId, answer, optionId, useDefault)
      const displayQuestion = useDefault ? 'Use the default definition' : answer
      setTurns((prev) => [...prev, { ...resp, original_question: displayQuestion }])
    } catch (e) {
      setTurns((prev) => [
        ...prev,
        {
          request_id: `err-${Date.now()}`,
          conversation_id: conversationId,
          state: 'FAILED',
          original_question: answer || 'Use default',
          error_message: e.message,
        },
      ])
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="app-shell">
      {/* Sidebar */}
      <aside className={`sidebar ${sidebarOpen ? 'open' : ''}`} aria-label="Workspace navigation">
        <div className="sidebar-header">
          <div className="brand">
            <div className="brand-mark">
              <Database size={18} />
            </div>
            <div>
              <div className="brand-title">ClarifySQL</div>
              <div className="brand-subtitle">Clarification-first Text-to-SQL</div>
            </div>
          </div>
          <button
            type="button"
            className="new-chat-btn"
            onClick={() => {
              setTurns([])
              setInputErr('')
              setSidebarOpen(false)
            }}
          >
            <Plus size={14} /> New question
          </button>
        </div>

        <div className="sidebar-scroll">
          <div>
            <div className="sidebar-section-label">Example starters</div>
            <div className="starter-list">
              {FEATURED_STARTERS.map((s) => (
                <button
                  key={s.q}
                  type="button"
                  className="sidebar-item-btn"
                  onClick={() => submitQuestion(s.q)}
                  disabled={busy}
                >
                  <Sparkles size={13} style={{ flexShrink: 0, marginTop: '2px', color: 'var(--teal)' }} />
                  <span className="truncate">{s.q}</span>
                </button>
              ))}
            </div>
          </div>

          {historyItems.length > 0 && (
            <div>
              <div className="sidebar-section-label">Recent questions</div>
              <div className="history-list">
                {historyItems.map((h) => (
                  <button
                    key={h.id}
                    type="button"
                    className="sidebar-item-btn"
                    onClick={() => submitQuestion(h.question)}
                    disabled={busy}
                  >
                    <MessageSquare size={13} style={{ flexShrink: 0, marginTop: '2px' }} />
                    <span className="truncate">{h.question}</span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="sidebar-footer">
          <button type="button" className="footer-tool-btn" onClick={() => openDialog('schema')}>
            <BookOpen size={14} /> Schema
          </button>
          <button type="button" className="footer-tool-btn" onClick={() => openDialog('definitions')}>
            <ShieldCheck size={14} /> Rules
          </button>
          <button type="button" className="footer-tool-btn" onClick={() => openDialog('audit')}>
            <History size={14} /> Audit
          </button>
        </div>
      </aside>

      {/* Main Content */}
      <div className="main-pane">
        <header className="topbar">
          <div className="topbar-left">
            <button
              type="button"
              className="mobile-menu-btn"
              aria-label="Toggle navigation menu"
              onClick={() => setSidebarOpen((v) => !v)}
            >
              <Menu size={18} />
            </button>

            <span className={`status-pill ${health?.db?.ok ? 'ok' : 'err'}`}>
              <span className="dot" />
              {health?.db?.ok ? `${health.db.backend.toUpperCase()} · READ-ONLY` : 'DB Offline'}
            </span>

            {health?.is_demo_data && (
              <span className="status-pill demo">Synthetic demo data</span>
            )}
          </div>

          <div className="topbar-right">
            <div className="mode-switch" role="group" aria-label="Query mode">
              <button
                type="button"
                className={mode === 'clarify_first' ? 'active' : ''}
                onClick={() => setMode('clarify_first')}
                title="Ask clarifying questions when intent is ambiguous (recommended)"
              >
                Clarify-first
              </button>
              <button
                type="button"
                className={mode === 'direct' ? 'active' : ''}
                onClick={() => setMode('direct')}
                title="Skip clarification and guess defaults (baseline comparison mode)"
              >
                Direct
              </button>
            </div>

            <button
              type="button"
              className="btn"
              onClick={() => openDialog('settings')}
              title="Settings, LLM provider & governance"
            >
              <Settings size={14} />
              <span>{health?.llm_provider || 'mock'}</span>
            </button>
          </div>
        </header>

        <main className="feed" onClick={() => sidebarOpen && setSidebarOpen(false)}>
          <div className="feed-inner">
            {turns.length === 0 ? (
              <section className="welcome-box">
                <div className="welcome-eyebrow">
                  <ShieldCheck size={13} /> Read-only · AST-validated · Zero guesswork
                </div>
                <h1 className="welcome-title">Ask the right question before writing SQL.</h1>
                <p className="welcome-desc">
                  Ask a business question over <strong>customers</strong>, <strong>orders</strong>, and{' '}
                  <strong>payments</strong>. When a term like <em>&ldquo;lost customers&rdquo;</em> or{' '}
                  <em>&ldquo;best customers&rdquo;</em> is ambiguous, ClarifySQL pauses to confirm your intended
                  definition and time period before running a validated, read-only query.
                </p>

                <div className="workflow-strip">
                  <div className="workflow-step">
                    <strong>1. Detect ambiguity</strong>
                    <span>Spots missing metrics, date ranges, thresholds, and statuses.</span>
                  </div>
                  <div className="workflow-step">
                    <strong>2. Validate SQL AST</strong>
                    <span>Blocks writes, multi-statements, and PII columns like <code>email</code>.</span>
                  </div>
                  <div className="workflow-step">
                    <strong>3. Explain with provenance</strong>
                    <span>Shows rows, chart, SQL, bound params, and explicit checks.</span>
                  </div>
                </div>

                <div className="starter-grid">
                  {FEATURED_STARTERS.slice(0, 6).map((s) => (
                    <button
                      key={s.q}
                      type="button"
                      className="starter-card"
                      onClick={() => submitQuestion(s.q)}
                    >
                      <span className={`starter-card-tag ${s.cls}`}>{s.tag}</span>
                      <span className="starter-card-q">{s.q}</span>
                    </button>
                  ))}
                </div>
              </section>
            ) : (
              turns.map((turn, idx) => (
                <TurnCard
                  key={`${turn.request_id}-${idx}`}
                  turn={turn}
                  isLatest={idx === turns.length - 1}
                  busy={busy}
                  onClarify={handleClarify}
                  onRetryPrompt={(q) => submitQuestion(q)}
                  onAskAlternative={(q) => submitQuestion(q)}
                />
              ))
            )}

            {busy && (
              <div className="card loading-line" role="status" aria-live="polite">
                <span className="spinner" />
                Analysing intent, grounding schema, and validating read-only SQL…
              </div>
            )}
            <div ref={feedEndRef} />
          </div>
        </main>

        <div className="composer-wrap">
          <form
            className="composer-form"
            onSubmit={(e) => {
              e.preventDefault()
              submitQuestion(question)
            }}
          >
            <input
              type="text"
              className="composer-input"
              placeholder='Ask a business question (e.g. "Show me our lost customers")…'
              value={question}
              onChange={(e) => {
                setQuestion(e.target.value)
                if (inputErr) setInputErr('')
              }}
              disabled={busy}
              aria-label="Business question"
            />
            <button type="submit" className="btn primary" disabled={busy} style={{ padding: '11px 16px' }}>
              <Send size={14} /> Ask
            </button>
          </form>
          <div className="composer-hint">
            <span style={{ color: inputErr ? 'var(--rose)' : undefined }}>
              {inputErr || `Mode: ${mode === 'clarify_first' ? 'Clarification-first (recommended)' : 'Direct baseline (skips clarification)'}`}
            </span>
            <span>Read-only · Sensitive PII blocked · Max 100 rows</span>
          </div>
        </div>
      </div>

      <AdminDialog
        open={dialogOpen}
        initialTab={dialogTab}
        onClose={() => setDialogOpen(false)}
        onSettingsChanged={refreshHealth}
        theme={theme}
        onThemeChange={setTheme}
      />
    </div>
  )
}
