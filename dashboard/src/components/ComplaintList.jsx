import React from 'react'
import { ShieldWarning, Info } from '@phosphor-icons/react'

export default function ComplaintList({ complaints = [] }) {
  const formatTimestamp = (ts) => {
    try {
      const date = new Date(ts)
      return date.toLocaleTimeString()
    } catch (e) {
      return ts
    }
  }

  return (
    <div className="panel-card" style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
      <div className="panel-title" style={{ borderBottom: '1px solid var(--border-light)', paddingBottom: '0.5rem', marginBottom: '0.25rem' }}>
        <ShieldWarning size={16} color="var(--color-block)" />
        Cybercrime Escalations Portal
      </div>

      <div style={{ fontSize: '0.75rem', color: 'var(--text-muted)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <span>SQLITE SYSTEM LOGS</span>
        <span className="badge badge-block" style={{ fontSize: '0.7rem' }}>
          {complaints.length} INCIDENTS
        </span>
      </div>

      <div style={{ maxHeight: '420px', overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: '0.75rem' }}>
        {complaints.length === 0 ? (
          <div style={{ padding: '2rem 1rem', textAlign: 'center', color: 'var(--text-muted)', fontSize: '0.8rem', border: '1px dashed var(--border-medium)', borderRadius: 'var(--radius-sm)' }}>
            No active security escalations logged in complaints.db.
          </div>
        ) : (
          complaints.map((c) => (
            <div
              key={c.complaint_id}
              style={{
                backgroundColor: 'rgba(239, 68, 68, 0.02)',
                border: '1px solid rgba(239, 68, 68, 0.15)',
                borderRadius: 'var(--radius-sm)',
                padding: '0.75rem',
                display: 'flex',
                flexDirection: 'column',
                gap: '0.5rem'
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span className="badge badge-block" style={{ fontSize: '0.75rem', padding: '0.1rem 0.4rem' }}>
                  {c.reference_id}
                </span>
                <span style={{ fontSize: '0.7rem', color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>
                  {formatTimestamp(c.filed_at)}
                </span>
              </div>

              <div style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>
                <div style={{ marginBottom: '0.2rem' }}>
                  <span style={{ color: 'var(--text-muted)', fontFamily: 'var(--font-mono)', fontSize: '0.7rem' }}>ATTACKER: </span>
                  <span style={{ fontFamily: 'var(--font-mono)', color: 'var(--text-primary)' }}>{c.attacker_identifier}</span>
                </div>
                <div>
                  <span style={{ color: 'var(--text-muted)', fontFamily: 'var(--font-mono)', fontSize: '0.7rem' }}>ACTION_ID: </span>
                  <span style={{ fontFamily: 'var(--font-mono)', fontSize: '0.65rem' }}>{c.evidence.action_id}</span>
                </div>
              </div>

              {c.evidence.reasons && c.evidence.reasons.length > 0 && (
                <div style={{ borderTop: '1px dashed rgba(255, 255, 255, 0.05)', paddingTop: '0.4rem', marginTop: '0.1rem' }}>
                  <div style={{ fontSize: '0.7rem', color: 'var(--text-muted)', display: 'flex', alignItems: 'center', gap: '0.25rem', marginBottom: '0.2rem' }}>
                    <Info size={10} /> EVIDENCE REASONS
                  </div>
                  <ul style={{ paddingLeft: '0.85rem', fontSize: '0.7rem', color: 'var(--text-muted)', margin: '0' }}>
                    {c.evidence.reasons.map((r, idx) => (
                      <li key={idx} style={{ marginBottom: '0.1rem' }}>{r}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          ))
        )}
      </div>
    </div>
  )
}
