import React, { useState } from 'react'
import { ClipboardText } from '@phosphor-icons/react'

export default function AuditTrail({ events }) {
  const [filter, setFilter] = useState('all')

  const filteredEvents = events.filter((e) => {
    if (filter === 'all') return true
    if (filter === 'block') return e.verdict === 'block_escalate'
    return e.verdict === filter
  })

  const formatCurrency = (val) => {
    return new Intl.NumberFormat('en-US', {
      style: 'currency',
      currency: 'USD',
      maximumFractionDigits: 0
    }).format(val)
  }

  const formatShortTime = (ts) => {
    try {
      const date = new Date(ts)
      return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
    } catch (e) {
      return ts
    }
  }

  const getVerdictStyle = (v) => {
    switch (v) {
      case 'execute': return { color: 'var(--color-execute)' }
      case 'constrain':
      case 'delay': return { color: 'var(--color-constrain)' }
      case 'verify': return { color: 'var(--color-verify)' }
      case 'block_escalate': return { color: 'var(--color-block)' }
      default: return { color: 'var(--text-muted)' }
    }
  }

  return (
    <div className="panel-card" style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
      <div className="panel-title">
        <ClipboardText size={16} />
        System Audit Trail Log
      </div>

      {/* Filters */}
      <div style={{ display: 'flex', gap: '0.4rem', flexWrap: 'wrap', marginBottom: '0.5rem' }}>
        {['all', 'execute', 'constrain', 'verify', 'block'].map((f) => (
          <button
            key={f}
            onClick={() => setFilter(f)}
            style={{
              backgroundColor: filter === f ? 'var(--border-medium)' : 'rgba(255,255,255,0.02)',
              border: '1px solid',
              borderColor: filter === f ? 'var(--border-focus)' : 'var(--border-light)',
              color: filter === f ? 'var(--text-primary)' : 'var(--text-secondary)',
              padding: '0.2rem 0.6rem',
              borderRadius: 'var(--radius-sm)',
              fontSize: '0.75rem',
              fontWeight: '600',
              cursor: 'pointer',
              textTransform: 'uppercase'
            }}
          >
            {f}
          </button>
        ))}
      </div>

      {/* Table container */}
      <div style={{ overflowX: 'auto' }}>
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '0.8rem', textAlign: 'left' }}>
          <thead>
            <tr style={{ borderBottom: '1px solid var(--border-medium)', color: 'var(--text-muted)' }}>
              <th style={{ padding: '0.5rem 0.25rem' }}>TIME</th>
              <th style={{ padding: '0.5rem 0.25rem' }}>ACTION</th>
              <th style={{ padding: '0.5rem 0.25rem' }}>AMOUNT</th>
              <th style={{ padding: '0.5rem 0.25rem' }}>DESTINATION</th>
              <th style={{ padding: '0.5rem 0.25rem' }}>VERDICT</th>
            </tr>
          </thead>
          <tbody>
            {filteredEvents.length === 0 ? (
              <tr>
                <td colSpan={5} style={{ padding: '1rem 0.25rem', textAlign: 'center', color: 'var(--text-muted)' }}>
                  No historical audits match filter criteria.
                </td>
              </tr>
            ) : (
              filteredEvents.map((e) => (
                <tr key={e.action_id} style={{ borderBottom: '1px solid var(--border-light)', color: 'var(--text-primary)' }}>
                  <td style={{ padding: '0.5rem 0.25rem', fontFamily: 'var(--font-mono)', color: 'var(--text-secondary)' }}>
                    {formatShortTime(e.timestamp)}
                  </td>
                  <td style={{ padding: '0.5rem 0.25rem', fontWeight: '600' }}>
                    {e.action_type.toUpperCase()}
                  </td>
                  <td style={{ padding: '0.5rem 0.25rem', fontFamily: 'var(--font-mono)' }}>
                    {formatCurrency(e.amount_usd)}
                  </td>
                  <td style={{ padding: '0.5rem 0.25rem', fontFamily: 'var(--font-mono)', color: 'var(--text-secondary)', maxWidth: '120px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={e.to}>
                    {e.to}
                  </td>
                  <td style={{ padding: '0.5rem 0.25rem', fontWeight: '700', ...getVerdictStyle(e.verdict) }}>
                    {e.verdict === 'block_escalate' ? 'BLOCK+ESCALATE' : e.verdict.toUpperCase()}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}

