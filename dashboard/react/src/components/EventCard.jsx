import React, { useState } from 'react'
import { CaretDown, CaretUp, CheckCircle, XCircle, ShieldCheck, ShieldWarning, IdentificationBadge, ClipboardText, Warning, Prohibit } from '@phosphor-icons/react'

export default function EventCard({ event }) {
  const [isCollapsed, setIsCollapsed] = useState(false)
  const [verifyStatus, setVerifyStatus] = useState('pending') // 'pending', 'approved', 'denied'

  const {
    action_id,
    action_type,
    to,
    amount_usd,
    rationale,
    verdict,
    risk_score,
    reasons,
    risk_assessment,
    complaint_ref,
    timestamp
  } = event

  const getVerdictDetails = (v) => {
    switch (v) {
      case 'execute':
        return {
          label: 'EXECUTE',
          color: 'var(--color-execute)',
          bg: 'rgba(16, 185, 129, 0.05)',
          border: '1px solid rgba(16, 185, 129, 0.25)',
          icon: <ShieldCheck size={16} color="var(--color-execute)" weight="bold" />
        }
      case 'constrain':
      case 'delay':
        return {
          label: v.toUpperCase(),
          color: 'var(--color-constrain)',
          bg: 'rgba(245, 158, 11, 0.05)',
          border: '1px solid rgba(245, 158, 11, 0.25)',
          icon: <ShieldWarning size={16} color="var(--color-constrain)" weight="bold" />
        }
      case 'verify':
        return {
          label: 'VERIFY',
          color: 'var(--color-verify)',
          bg: 'rgba(59, 130, 246, 0.05)',
          border: '1px solid rgba(59, 130, 246, 0.25)',
          icon: <IdentificationBadge size={16} color="var(--color-verify)" weight="bold" />
        }
      case 'block_escalate':
        return {
          label: 'BLOCK + ESCALATE',
          color: 'var(--color-block)',
          bg: 'rgba(239, 68, 68, 0.05)',
          border: '1px solid rgba(239, 68, 68, 0.25)',
          icon: <Prohibit size={16} color="var(--color-block)" weight="bold" />
        }
      default:
        return {
          label: 'UNKNOWN',
          color: 'var(--text-muted)',
          bg: 'var(--bg-card)',
          border: '1px solid var(--border-light)',
          icon: <Warning size={16} />
        }
    }
  }

  const verdictConfig = getVerdictDetails(verdict)

  const formatCurrency = (val) => {
    return new Intl.NumberFormat('en-US', {
      style: 'currency',
      currency: 'USD'
    }).format(val)
  }

  const formatTimestamp = (ts) => {
    try {
      const date = new Date(ts)
      return date.toLocaleTimeString() + ' ' + date.toLocaleDateString()
    } catch (e) {
      return ts
    }
  }

  const handleVerify = (approved) => {
    setVerifyStatus(approved ? 'approved' : 'denied')
  }

  return (
    <div
      style={{
        backgroundColor: verdictConfig.bg,
        border: verdictConfig.border,
        borderRadius: 'var(--radius-md)',
        marginBottom: '1rem',
        padding: '1.25rem',
        transition: 'all 0.2s ease-in-out',
        display: 'flex',
        flexDirection: 'column',
        gap: '0.75rem'
      }}
    >
      {/* Top row: Verdict Badge, Type, Amount, Collapse Trigger */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
          <span
            className="badge"
            style={{
              backgroundColor: 'rgba(255, 255, 255, 0.03)',
              borderColor: 'var(--border-light)',
              color: 'var(--text-primary)',
              fontFamily: 'var(--font-mono)',
              fontSize: '0.7rem'
            }}
          >
            {action_type.toUpperCase()}
          </span>
          <span style={{ fontSize: '1.1rem', fontWeight: '800', fontFamily: 'var(--font-mono)', color: 'var(--text-primary)' }}>
            {formatCurrency(amount_usd)}
          </span>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', color: verdictConfig.color, fontSize: '0.8rem', fontWeight: '700', letterSpacing: '0.05em' }}>
            {verdictConfig.icon}
            {verdictConfig.label}
          </div>

          <button
            onClick={() => setIsCollapsed(!isCollapsed)}
            style={{
              background: 'none',
              border: 'none',
              color: 'var(--text-secondary)',
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'center',
              padding: '0.2rem'
            }}
            aria-label={isCollapsed ? "Expand Details" : "Collapse Details"}
          >
            {isCollapsed ? <CaretDown size={18} /> : <CaretUp size={18} />}
          </button>
        </div>
      </div>

      {/* Basic summary (always visible) */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
        <div style={{ fontSize: '0.85rem', color: 'var(--text-secondary)' }}>
          <span style={{ color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>TO: </span>
          <span style={{ fontFamily: 'var(--font-mono)', color: 'var(--text-primary)' }}>{to}</span>
        </div>
        <div style={{ fontSize: '0.9rem', color: 'var(--text-primary)' }}>
          {rationale}
        </div>
      </div>

      {/* Collapsible Details */}
      {!isCollapsed && (
        <div style={{ borderTop: '1px solid var(--border-light)', paddingTop: '0.75rem', marginTop: '0.25rem', display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          
          {/* Risk Scores Grid */}
          <div>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.5rem' }}>
              <span style={{ fontSize: '0.8rem', fontWeight: '600', color: 'var(--text-secondary)' }}>AGGREGATE RISK SCORE</span>
              <span style={{ fontSize: '0.9rem', fontWeight: '800', fontFamily: 'var(--font-mono)', color: risk_score > 0.75 ? 'var(--color-block)' : risk_score > 0.40 ? 'var(--color-constrain)' : 'var(--color-execute)' }}>
                {(risk_score * 100).toFixed(0)}%
              </span>
            </div>
            <div style={{ width: '100%', height: '6px', backgroundColor: 'rgba(255,255,255,0.05)', borderRadius: '3px', overflow: 'hidden' }}>
              <div style={{
                width: `${risk_score * 100}%`,
                height: '100%',
                backgroundColor: risk_score > 0.75 ? 'var(--color-block)' : risk_score > 0.40 ? 'var(--color-constrain)' : 'var(--color-execute)',
                borderRadius: '3px'
              }} />
            </div>
          </div>

          {/* Individual Assessment Vectors */}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(130px, 1fr))', gap: '0.75rem', backgroundColor: 'rgba(0,0,0,0.2)', padding: '0.75rem', borderRadius: 'var(--radius-sm)' }}>
            <div>
              <div style={{ fontSize: '0.7rem', color: 'var(--text-muted)', textTransform: 'uppercase' }}>Identity</div>
              <div style={{ fontSize: '0.85rem', fontWeight: '700', color: risk_assessment.identity_ok ? 'var(--color-execute)' : 'var(--color-block)' }}>
                {risk_assessment.identity_ok ? 'VERIFIED' : 'UNTRUSTED'}
              </div>
            </div>
            <div>
              <div style={{ fontSize: '0.7rem', color: 'var(--text-muted)', textTransform: 'uppercase' }}>Policy Limits</div>
              <div style={{ fontSize: '0.85rem', fontWeight: '700', color: risk_assessment.policy_violated ? 'var(--color-block)' : 'var(--color-execute)' }}>
                {risk_assessment.policy_violated ? 'BREACHED' : 'COMPLIANT'}
              </div>
            </div>
            <div>
              <div style={{ fontSize: '0.7rem', color: 'var(--text-muted)', textTransform: 'uppercase' }}>Memory Match</div>
              <div style={{ fontSize: '0.85rem', fontWeight: '700', color: 'var(--text-primary)' }}>
                {risk_assessment.memory_match ? 'MATCHED' : 'UNSEEN'}
              </div>
            </div>
            <div>
              <div style={{ fontSize: '0.7rem', color: 'var(--text-muted)', textTransform: 'uppercase' }}>Intent Anomaly</div>
              <div style={{ fontSize: '0.85rem', fontWeight: '700', color: risk_assessment.intent_score > 0.50 ? 'var(--color-block)' : 'var(--text-primary)' }}>
                {(risk_assessment.intent_score * 100).toFixed(0)}%
              </div>
            </div>
            <div>
              <div style={{ fontSize: '0.7rem', color: 'var(--text-muted)', textTransform: 'uppercase' }}>Behavioral Anomaly</div>
              <div style={{ fontSize: '0.85rem', fontWeight: '700', color: risk_assessment.anomaly_score > 0.50 ? 'var(--color-block)' : 'var(--text-primary)' }}>
                {(risk_assessment.anomaly_score * 100).toFixed(0)}%
              </div>
            </div>
          </div>

          {/* Audit Reasons */}
          {reasons && reasons.length > 0 && (
            <div>
              <div style={{ fontSize: '0.75rem', fontWeight: '600', color: 'var(--text-secondary)', marginBottom: '0.25rem' }}>EVALUATION RATIONALE</div>
              <ul style={{ paddingLeft: '1rem', fontSize: '0.8rem', color: 'var(--text-secondary)' }}>
                {reasons.map((r, idx) => (
                  <li key={idx} style={{ marginBottom: '0.2rem' }}>{r}</li>
                ))}
              </ul>
            </div>
          )}

          {/* Verdict Interactive States */}
          {verdict === 'verify' && (
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', borderTop: '1px solid var(--border-light)', paddingTop: '0.75rem' }}>
              <span style={{ fontSize: '0.8rem', color: 'var(--text-secondary)', fontWeight: '600' }}>HUMAN-IN-THE-LOOP OVERRIDE:</span>
              {verifyStatus === 'pending' ? (
                <div style={{ display: 'flex', gap: '0.5rem' }}>
                  <button
                    onClick={() => handleVerify(true)}
                    style={{
                      backgroundColor: 'rgba(16, 185, 129, 0.1)',
                      color: 'var(--color-execute)',
                      border: '1px solid rgba(16, 185, 129, 0.3)',
                      padding: '0.3rem 0.6rem',
                      borderRadius: 'var(--radius-sm)',
                      cursor: 'pointer',
                      fontSize: '0.75rem',
                      fontWeight: '700',
                      display: 'flex',
                      alignItems: 'center',
                      gap: '0.3rem'
                    }}
                  >
                    <CheckCircle size={14} weight="bold" /> Approve
                  </button>
                  <button
                    onClick={() => handleVerify(false)}
                    style={{
                      backgroundColor: 'rgba(239, 68, 68, 0.1)',
                      color: 'var(--color-block)',
                      border: '1px solid rgba(239, 68, 68, 0.3)',
                      padding: '0.3rem 0.6rem',
                      borderRadius: 'var(--radius-sm)',
                      cursor: 'pointer',
                      fontSize: '0.75rem',
                      fontWeight: '700',
                      display: 'flex',
                      alignItems: 'center',
                      gap: '0.3rem'
                    }}
                  >
                    <XCircle size={14} weight="bold" /> Deny
                  </button>
                </div>
              ) : (
                <div style={{
                  fontSize: '0.8rem',
                  fontWeight: '700',
                  color: verifyStatus === 'approved' ? 'var(--color-execute)' : 'var(--color-block)',
                  display: 'flex',
                  alignItems: 'center',
                  gap: '0.35rem'
                }}>
                  {verifyStatus === 'approved' ? <CheckCircle size={16} weight="bold" /> : <XCircle size={16} weight="bold" />}
                  ACTION {verifyStatus.toUpperCase()} BY OPERATOR
                </div>
              )}
            </div>
          )}

          {/* Block Escalation Reference display */}
          {verdict === 'block_escalate' && (
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', borderTop: '1px solid var(--border-light)', paddingTop: '0.75rem', fontSize: '0.8rem' }}>
              <span style={{ color: 'var(--text-secondary)', fontWeight: '600' }}>INCIDENT ESCALATION:</span>
              {complaint_ref ? (
                <span className="badge badge-block" style={{ fontSize: '0.75rem', letterSpacing: '0.05rem' }}>
                  {complaint_ref}
                </span>
              ) : (
                <span style={{ color: 'var(--text-muted)', fontStyle: 'italic' }}>Pending backend logging...</span>
              )}
            </div>
          )}

          {/* Meta Information */}
          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.7rem', color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>
            <span>ID: {action_id}</span>
            <span>{formatTimestamp(timestamp)}</span>
          </div>
        </div>
      )}
    </div>
  )
}

