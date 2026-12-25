import React, { useState } from 'react'
import {
  Sparkles,
  HelpCircle,
  CheckCircle2,
  ShieldAlert,
  Download,
  Code2,
  ChevronDown,
  RotateCcw,
  Check,
  AlertCircle,
} from 'lucide-react'
import { api } from '../api.js'
import ResultChart from './ResultChart.jsx'

function finalChipClass(state) {
  if (state === 'ANSWERED') return 'final-ok'
  if (state === 'NEEDS_CLARIFICATION' || state === 'WAITING_FOR_USER') return 'final-clarify'
  if (state === 'BLOCKED' || state === 'FAILED' || state === 'UNSUPPORTED') return 'final-block'
  return ''
}

function formatCell(val) {
  if (val === null || val === undefined) return '—'
  if (typeof val === 'number') {
    return Number.isInteger(val) ? val.toLocaleString() : val.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  }
  return String(val)
}

export default function TurnCard({ turn, isLatest, busy, onClarify, onRetryPrompt, onAskAlternative }) {
  const [customAnswer, setCustomAnswer] = useState('')
  const [sqlOpen, setSqlOpen] = useState(false)

  const handleCustomSubmit = (e) => {
    e.preventDefault()
    if (!customAnswer.trim()) return
    onClarify(turn.conversation_id, customAnswer.trim(), null, false)
    setCustomAnswer('')
  }

  return (
    <div className="turn-block">
      {/* User Question */}
      <div className="user-bubble-row">
        <div className="user-bubble">{turn.original_question || turn.submittedAnswer}</div>
      </div>

      {/* State Machine Trace */}
      {turn.state_history?.length > 0 && (
        <div className="state-trace" aria-label="Query pipeline state trace">
          {turn.state_history.map((st, idx) => {
            const isLast = idx === turn.state_history.length - 1
            return (
              <React.Fragment key={`${st.state}-${idx}`}>
                <span className={`state-chip ${isLast ? finalChipClass(turn.state) : ''}`}>
                  {st.state}
                </span>
                {!isLast && <span aria-hidden="true">→</span>}
              </React.Fragment>
            )
          })}
        </div>
      )}

      {/* NEEDS_CLARIFICATION Card */}
      {turn.state === 'NEEDS_CLARIFICATION' && turn.clarification && (
        <section className="card clarify-card" aria-label="Clarification required">
          <div className="card-eyebrow">
            <HelpCircle size={14} />
            Clarification needed
            {turn.clarification.ambiguity_dimensions?.length > 0 && (
              <span className="badge" style={{ marginLeft: '6px' }}>
                {turn.clarification.ambiguity_dimensions.join(' · ')}
              </span>
            )}
          </div>
          <h2 className="clarify-question">{turn.clarification.question}</h2>

          <div className="option-grid">
            {turn.clarification.options.map((opt) => (
              <button
                key={opt.id}
                type="button"
                className="option-btn"
                disabled={busy || !isLatest}
                onClick={() => onClarify(turn.conversation_id, opt.value, opt.id, false)}
              >
                <strong>{opt.label}</strong>
                {opt.description && <span>{opt.description}</span>}
              </button>
            ))}
          </div>

          {isLatest && (
            <form className="clarify-custom-row" onSubmit={handleCustomSubmit}>
              <input
                type="text"
                placeholder="Or type your own definition (e.g. last 60 days)…"
                value={customAnswer}
                onChange={(e) => setCustomAnswer(e.target.value)}
                disabled={busy}
                aria-label="Custom clarification answer"
              />
              <button type="submit" className="btn primary" disabled={busy || !customAnswer.trim()}>
                Confirm
              </button>
              {turn.clarification.default_option_label && (
                <button
                  type="button"
                  className="btn subtle"
                  disabled={busy}
                  onClick={() => onClarify(turn.conversation_id, '', null, true)}
                >
                  Use default
                </button>
              )}
            </form>
          )}
        </section>
      )}

      {/* ANSWERED Result Card */}
      {turn.state === 'ANSWERED' && turn.result && (
        <section className="card" aria-label="Query answer">
          <div className="result-header">
            <div style={{ minWidth: 0 }}>
              <div className="card-eyebrow ok">
                <CheckCircle2 size={14} /> Verified read-only result
              </div>
              <h2 className="result-headline">{turn.result.headline}</h2>
              <p className="result-summary">{turn.result.summary}</p>
            </div>
            <a
              className="btn"
              href={api.exportCsvUrl(turn.conversation_id)}
              download
              style={{ textDecoration: 'none' }}
            >
              <Download size={14} /> Export CSV
            </a>
          </div>

          <div className="meta-chips">
            {turn.result.is_demo_data && <span className="meta-chip demo">Synthetic demo data</span>}
            {turn.result.metric_definition && (
              <span className="meta-chip"><strong>Definition:</strong> {turn.result.metric_definition}</span>
            )}
            {turn.result.applied_filters.map((f) => (
              <span key={f} className="meta-chip">{f}</span>
            ))}
          </div>

          {turn.result.chart_hint && (
            <ResultChart rows={turn.result.rows} chartHint={turn.result.chart_hint} />
          )}

          {turn.result.rows.length > 0 && (
            <div className="table-wrapper" tabIndex={0} role="region" aria-label="Query results table">
              <table className="data-table">
                <caption>{turn.result.headline}</caption>
                <thead>
                  <tr>
                    {turn.result.columns.map((col) => (
                      <th key={col}>{col.replaceAll('_', ' ')}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {turn.result.rows.map((row, rIdx) => (
                    <tr key={rIdx}>
                      {turn.result.columns.map((col) => (
                        <td key={col}>{formatCell(row[col])}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="result-footer-bar">
            <span>
              {turn.result.row_count} row(s){turn.result.truncated ? ' (capped at limit)' : ''} ·{' '}
              {turn.result.execution_ms.toFixed(1)} ms · Tables: {turn.result.tables_used.join(', ')} · Provider: {turn.provider_used}
            </span>
          </div>

          <details
            className="provenance-details"
            open={sqlOpen}
            onToggle={(e) => setSqlOpen(e.currentTarget.open)}
          >
            <summary>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: '7px' }}>
                <Code2 size={14} /> Inspect generated SQL, parameters &amp; reliability checks
              </span>
              <ChevronDown size={14} style={{ transform: sqlOpen ? 'rotate(180deg)' : 'none', transition: 'transform 0.15s' }} />
            </summary>
            <div className="provenance-body">
              <div>
                <div style={{ fontSize: '11px', fontWeight: 600, color: 'var(--text-muted)', margin: '10px 0 4px', textTransform: 'uppercase' }}>
                  Parameterized SQL (hash: {turn.result.sql_hash})
                </div>
                <pre className="sql-block">{turn.result.sql}</pre>
              </div>

              {Object.keys(turn.result.params || {}).length > 0 && (
                <div>
                  <div style={{ fontSize: '11px', fontWeight: 600, color: 'var(--text-muted)', marginBottom: '4px', textTransform: 'uppercase' }}>
                    Bound Parameters
                  </div>
                  <pre className="sql-block" style={{ fontSize: '11.5px' }}>
                    {JSON.stringify(turn.result.params, null, 2)}
                  </pre>
                </div>
              )}

              <div>
                <div style={{ fontSize: '11px', fontWeight: 600, color: 'var(--text-muted)', marginBottom: '6px', textTransform: 'uppercase' }}>
                  Explicit Reliability Checklist (no fake confidence %)
                </div>
                <div className="checklist-grid">
                  {Object.entries(turn.confidence_checklist || {}).map(([key, passed]) => (
                    <div key={key} className={`check-pill ${passed ? 'pass' : ''}`}>
                      {passed ? <Check size={12} /> : <AlertCircle size={12} />}
                      <span>{key.replaceAll('_', ' ')}</span>
                    </div>
                  ))}
                </div>
              </div>

              {turn.result.assumptions?.length > 0 && (
                <div>
                  <div style={{ fontSize: '11px', fontWeight: 600, color: 'var(--text-muted)', marginBottom: '4px', textTransform: 'uppercase' }}>
                    Applied Assumptions
                  </div>
                  <ul style={{ margin: 0, paddingLeft: '18px', fontSize: '12px', color: 'var(--text-secondary)' }}>
                    {turn.result.assumptions.map((a, i) => <li key={i}>{a}</li>)}
                  </ul>
                </div>
              )}
            </div>
          </details>
        </section>
      )}

      {/* UNSUPPORTED / BLOCKED / FAILED Card */}
      {(turn.state === 'UNSUPPORTED' || turn.state === 'BLOCKED' || turn.state === 'FAILED') && (
        <section className="card alert-card" aria-label="Query stopped safely">
          <div className="card-eyebrow err">
            <ShieldAlert size={14} />
            {turn.state === 'UNSUPPORTED' ? 'Unsupported request' : turn.state === 'BLOCKED' ? 'Blocked by safety policy' : 'Unable to complete'}
          </div>
          <p style={{ margin: '4px 0 0', fontSize: '14px', fontWeight: 500 }}>{turn.error_message}</p>

          <div className="alt-chips">
            {turn.state === 'FAILED' && (
              <button type="button" className="btn" onClick={() => onRetryPrompt(turn.original_question)}>
                <RotateCcw size={13} /> Retry question
              </button>
            )}
            {(turn.suggested_alternatives || []).map((alt) => (
              <button key={alt} type="button" className="btn" onClick={() => onAskAlternative(alt)}>
                <Sparkles size={13} /> {alt}
              </button>
            ))}
          </div>
        </section>
      )}
    </div>
  )
}
