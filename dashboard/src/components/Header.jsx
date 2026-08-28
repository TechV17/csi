import React from 'react'
import { WifiHigh, WifiSlash, Cpu, ArrowsCounterClockwise } from '@phosphor-icons/react'

export default function Header({ agentStatus, isConnected, handleReset }) {
  const { status } = agentStatus || { status: 'active' }

  return (
    <header className="workspace-header">
      {/* Title */}
      <div>
        <h1 className="page-heading">
          Aegis
        </h1>
        <p className="page-subheading">
          Monitor transaction proposals and security verdicts in real-time.
        </p>
      </div>

      {/* Actions and Status */}
      <div className="header-status-actions">
        {/* Connection status */}
        <div className={`badge ${isConnected ? 'badge-execute' : 'badge-block'}`}>
          {isConnected ? <WifiHigh size={14} weight="bold" /> : <WifiSlash size={14} weight="bold" />}
          {isConnected ? 'LIVE FEED ACTIVE' : 'STREAM DISCONNECTED'}
        </div>

        {/* Agent status */}
        <div className={`badge ${status === 'locked' ? 'badge-block animate-pulse-soft' : 'badge-execute'}`}>
          <Cpu size={14} weight="bold" />
          AGENT: {status.toUpperCase()}
        </div>

        {/* Reset Action */}
        <button onClick={handleReset} className="btn-reset">
          <ArrowsCounterClockwise size={14} />
          Reset Simulation
        </button>
      </div>
    </header>
  )
}
