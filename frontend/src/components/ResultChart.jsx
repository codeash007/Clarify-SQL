import React from 'react'

const COLORS = ['#0d9488', '#be123c', '#0f2942', '#d97706']

function fmtShort(val) {
  const n = Number(val)
  if (!Number.isFinite(n)) return String(val)
  if (Math.abs(n) >= 1000) return `${(n / 1000).toFixed(1)}k`
  return String(Math.round(n * 100) / 100)
}

export default function ResultChart({ rows, chartHint }) {
  if (!chartHint || !rows || rows.length < 2) return null

  const { type, x, series } = chartHint
  const subset = rows.slice(0, 12)
  const maxVal = Math.max(
    1,
    ...subset.flatMap((r) => series.map((s) => Number(r[s]) || 0))
  )

  if (type === 'horizontal_bar') {
    const key = series[0]
    return (
      <div className="chart-box" aria-label={`Bar chart of ${key} by ${x}`}>
        <div className="chart-legend">
          <span>
            <i className="legend-swatch" style={{ background: COLORS[0] }} />
            {key.replaceAll('_', ' ')}
          </span>
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: '7px' }}>
          {subset.map((r, i) => {
            const val = Number(r[key]) || 0
            const pct = Math.max(2, (val / maxVal) * 100)
            return (
              <div key={i} style={{ display: 'grid', gridTemplateColumns: '140px 1fr 70px', gap: '10px', alignItems: 'center', fontSize: '12px' }}>
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: 'var(--text-secondary)' }}>
                  {String(r[x] ?? '')}
                </span>
                <div style={{ height: '14px', background: 'var(--bg-subtle)', borderRadius: '4px', overflow: 'hidden' }}>
                  <div style={{ height: '100%', width: `${pct}%`, background: COLORS[0], borderRadius: '4px' }} />
                </div>
                <span style={{ textAlign: 'right', fontVariantNumeric: 'tabular-nums', fontWeight: 600 }}>
                  {fmtShort(val)}
                </span>
              </div>
            )
          })}
        </div>
      </div>
    )
  }

  // Vertical bar or grouped bar
  const height = 170
  const padTop = 18
  const padBottom = 30
  const innerH = height - padTop - padBottom
  const colW = 100 / subset.length

  return (
    <div className="chart-box" aria-label={`Chart of ${series.join(', ')} by ${x}`}>
      <div className="chart-legend">
        {series.map((s, idx) => (
          <span key={s}>
            <i className="legend-swatch" style={{ background: COLORS[idx % COLORS.length] }} />
            {s.replaceAll('_', ' ')}
          </span>
        ))}
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: `repeat(${subset.length}, minmax(36px, 1fr))`, gap: '8px', alignItems: 'end', height: `${height}px`, paddingTop: `${padTop}px` }}>
        {subset.map((r, i) => (
          <div key={i} style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '6px', height: '100%', justifyContent: 'flex-end' }}>
            <div style={{ display: 'flex', alignItems: 'flex-end', justifyContent: 'center', gap: '3px', width: '100%', height: `${innerH}px` }}>
              {series.map((s, si) => {
                const val = Number(r[s]) || 0
                const hPct = Math.max(val > 0 ? 4 : 0, (val / maxVal) * 100)
                return (
                  <div
                    key={s}
                    title={`${r[x]} · ${s}: ${val}`}
                    style={{
                      width: series.length > 1 ? '44%' : '68%',
                      maxWidth: '34px',
                      height: `${hPct}%`,
                      background: COLORS[si % COLORS.length],
                      borderRadius: '4px 4px 0 0',
                      position: 'relative',
                    }}
                  />
                )
              })}
            </div>
            <span style={{ fontSize: '10.5px', color: 'var(--text-muted)', whiteSpace: 'nowrap' }}>
              {String(r[x] ?? '').slice(-5)}
            </span>
          </div>
        ))}
      </div>
    </div>
  )
}
