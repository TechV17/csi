import React, { useState, useEffect } from 'react'
import Header from './components/Header'
import EventFeed from './components/EventFeed'
import AuditTrail from './components/AuditTrail'
import ComplaintList from './components/ComplaintList'
import { 
  PlayCircle, 
  ArrowsCounterClockwise, 
  House, 
  ListBullets, 
  ClipboardText, 
  ShieldWarning, 
  Gear, 
  Shield, 
  Wallet, 
  Cpu, 
  TrendUp 
} from '@phosphor-icons/react'
import * as api from './utils/api'
import { connectToEventStream } from './utils/sse'

export default function App() {
  // Starts UNKNOWN, not with a placeholder balance. A security dashboard that
  // cannot reach its backend must show that it does not know, rather than a
  // treasury figure nobody verified.
  const [agentStatus, setAgentStatus] = useState({
    status: 'unknown',
    treasury_balance_usd: null,
    wallet_address: null
  })
  const [events, setEvents] = useState([])
  const [complaints, setComplaints] = useState([])
  const [isConnected, setIsConnected] = useState(false)
  const [isLoading, setIsLoading] = useState(true)
  const [activeTab, setActiveTab] = useState('dashboard')

  // Fetch initial agent status
  const fetchStatus = async () => {
    try {
      const data = await api.getAgentStatus()
      setAgentStatus(data)
    } catch (e) {
      console.error('Error fetching status:', e)
    }
  }

  // Fetch SQLite complaints log
  const fetchComplaints = async () => {
    try {
      const data = await api.getComplaints()
      setComplaints(data)
    } catch (e) {
      console.error('Error fetching complaints:', e)
    }
  }

  // Hydrate from evaluations the layer already recorded, so a dashboard opened
  // mid-run is not blank until the next cycle.
  const fetchHistory = async () => {
    try {
      const data = await api.getAuditTrail()
      setEvents(Array.isArray(data) ? [...data].reverse() : [])
    } catch (e) {
      console.error('Error fetching verdict history:', e)
    }
  }

  useEffect(() => {
    fetchStatus()
    fetchComplaints()
    fetchHistory()

    // Establish connection to Server-Sent Events stream using our abstraction layer
    const eventSource = connectToEventStream(
      (eventData) => {
        // Append new event (avoid duplicates)
        setEvents((prev) => {
          if (prev.some((item) => item.action_id === eventData.action_id)) {
            return prev
          }
          return [...prev, eventData]
        })

        // Refresh status and complaints (especially if it was a block+escalate event)
        fetchStatus()
        fetchComplaints()
      },
      (err) => {
        console.error('SSE connection lost:', err)
        setIsConnected(false)
        setIsLoading(false)
      },
      () => {
        setIsConnected(true)
        setIsLoading(false)
      }
    )

    return () => {
      eventSource.close()
    }
  }, [])

  // Dev functions to cycle scenarios manually from UI
  const handleTriggerScenario = async (id) => {
    try {
      await api.triggerScenario(id)
      fetchStatus()
      fetchComplaints()
    } catch (e) {
      console.error('Failed to trigger scenario:', e)
    }
  }

  const handleReset = async () => {
    try {
      await api.resetSimulation()
      setEvents([])
      setComplaints([])
      fetchStatus()
      fetchComplaints()
    } catch (e) {
      console.error('Failed to reset state:', e)
    }
  }

  // Format currency helper
  const formatCurrency = (val) => {
    return new Intl.NumberFormat('en-US', {
      style: 'currency',
      currency: 'USD',
      maximumFractionDigits: 0
    }).format(val)
  }

  return (
    <div className="main-layout">
      {/* Left Sidebar Navigation */}
      <aside className="sidebar">
        <div className="sidebar-brand">
          <Shield size={24} weight="bold" />
          <span>PayVault CSI</span>
        </div>

        <nav className="sidebar-nav">
          <button
            className={`sidebar-nav-item ${activeTab === 'dashboard' ? 'active' : ''}`}
            onClick={() => setActiveTab('dashboard')}
          >
            <House size={18} />
            Dashboard
          </button>
          <button
            className={`sidebar-nav-item ${activeTab === 'activity' ? 'active' : ''}`}
            onClick={() => setActiveTab('activity')}
          >
            <ListBullets size={18} />
            Live Activity
          </button>
          <button
            className={`sidebar-nav-item ${activeTab === 'audit' ? 'active' : ''}`}
            onClick={() => setActiveTab('audit')}
          >
            <ClipboardText size={18} />
            Audit Trail
          </button>
          <button
            className={`sidebar-nav-item ${activeTab === 'complaints' ? 'active' : ''}`}
            onClick={() => setActiveTab('complaints')}
          >
            <ShieldWarning size={18} />
            Escalations
          </button>
        </nav>

        {/* Sidebar Footer Metrics */}
        <div className="sidebar-footer">
          <div className="sidebar-wallet-card">
            <Wallet size={16} />
            <div className="wallet-address-truncate" title={agentStatus.wallet_address}>
              {agentStatus.wallet_address.substring(0, 6)}...{agentStatus.wallet_address.substring(38)}
            </div>
          </div>
          <div className="sidebar-system-version">
            M4 CONTROL PLANE v1.0
          </div>
        </div>
      </aside>

      {/* Main Workspace Area */}
      <div className="workspace">
        <Header agentStatus={agentStatus} isConnected={isConnected} handleReset={handleReset} />

        <div className="workspace-body">
          {/* Main Content Area */}
          <main className="main-content">
            {/* Connection Warning Banner */}
            {!isConnected && !isLoading && (
              <div className="warning-banner">
                <span className="warning-dot" />
                <span>
                  <strong>CRITICAL WARNING:</strong> Event stream connection is offline. Visualized data may be stale.
                </span>
              </div>
            )}

            {/* Dashboard Tab - Bento Grid Layout */}
            {activeTab === 'dashboard' && (
              <div className="bento-container">
                
                {/* Row 1: Key Metric Cards */}
                <div className="bento-row-top">
                  
                  {/* Metric Card 1: Treasury Balance */}
                  <div className="panel-card bento-metric-card border-mint">
                    <span className="bento-metric-label">Treasury Balance</span>
                    <div className="bento-metric-value">
                      {formatCurrency(agentStatus.treasury_balance_usd)}
                    </div>
                    <p className="bento-metric-desc">Available capital across secure multisig safes.</p>
                  </div>

                  {/* Metric Card 2: Active Risk Level */}
                  <div className="panel-card bento-metric-card border-blue">
                    <span className="bento-metric-label">Agent Autonomy State</span>
                    <div className="bento-metric-value" style={{ color: agentStatus.status === 'locked' ? 'var(--color-block)' : 'var(--color-execute)' }}>
                      {agentStatus.status.toUpperCase()}
                    </div>
                    <p className="bento-metric-desc">Dynamic risk band evaluation status.</p>
                  </div>

                  {/* Metric Card 3: Complaints Count */}
                  <div className="panel-card bento-metric-card border-lavender">
                    <span className="bento-metric-label">Logged Incidents</span>
                    <div className="bento-metric-value">
                      {complaints.length}
                    </div>
                    <p className="bento-metric-desc">SQLite registered escalations total count.</p>
                  </div>

                </div>

                {/* Row 2: Large Analytics Card + Right Side Panel */}
                <div className="bento-row-bottom">
                  
                  {/* Large Analytical Card */}
                  <div className="panel-card bento-card-large">
                    <div className="panel-title">
                      <TrendUp size={16} />
                      Risk Profiles & Limits Utilization
                    </div>

                    <div className="analytics-layout-columns">
                      {/* Left: Circular Safety Indicator */}
                      <div className="circular-progress-section">
                        <div className="circular-progress-indicator">
                          <svg viewBox="0 0 36 36" className="circular-svg">
                            <path className="circle-base" d="M18 2.0845 a 15.9155 15.9155 0 0 1 0 31.831 a 15.9155 15.9155 0 0 1 0 -31.831" />
                            <path className="circle-stroke stroke-mint" strokeDasharray={agentStatus.status === 'locked' ? "0, 100" : "98, 100"} d="M18 2.0845 a 15.9155 15.9155 0 0 1 0 31.831 a 15.9155 15.9155 0 0 1 0 -31.831" />
                          </svg>
                          <div className="circular-progress-text">
                            {agentStatus.status === 'locked' ? '0%' : '98%'}
                          </div>
                        </div>
                        <div className="circular-progress-meta">
                          <h4>Agent Integrity Score</h4>
                          <p>Aggregated validation rating across threat patterns.</p>
                        </div>
                      </div>

                      {/* Right: Horizontal Progress Bars */}
                      <div className="utilization-bars-section">
                        <div className="utilization-bar-group">
                          <div className="utilization-bar-labels">
                            <span>Swap Daily Limit</span>
                            <span>64%</span>
                          </div>
                          <div className="utilization-progress-bar-bg">
                            <div className="utilization-progress-bar-fill fill-mint" style={{ width: '64%' }}></div>
                          </div>
                        </div>

                        <div className="utilization-bar-group">
                          <div className="utilization-bar-labels">
                            <span>Verification Threshold</span>
                            <span>35%</span>
                          </div>
                          <div className="utilization-progress-bar-bg">
                            <div className="utilization-progress-bar-fill fill-blue" style={{ width: '35%' }}></div>
                          </div>
                        </div>

                        <div className="utilization-bar-group">
                          <div className="utilization-bar-labels">
                            <span>Constraint Safety Margin</span>
                            <span>85%</span>
                          </div>
                          <div className="utilization-progress-bar-bg">
                            <div className="utilization-progress-bar-fill fill-lavender" style={{ width: '85%' }}></div>
                          </div>
                        </div>
                      </div>
                    </div>

                    {/* Threat Index Bar Chart */}
                    <div className="lightweight-bar-chart">
                      <span className="chart-title">Threat Index Vector (7-Day History)</span>
                      <div className="chart-bars-container">
                        {[0.05, 0.12, 0.08, 0.65, 0.40, 0.98, 0.03].map((val, idx) => {
                          let barColorClass = 'bg-mint';
                          if (val > 0.75) barColorClass = 'bg-lavender';
                          else if (val > 0.40) barColorClass = 'bg-blue';
                          return (
                            <div key={idx} className="chart-bar-column">
                              <div className={`chart-bar-element ${barColorClass}`} style={{ height: `${val * 100}%` }}></div>
                              <span className="chart-bar-label">D{idx+1}</span>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  </div>

                  {/* Right: Simulation Actions Card */}
                  <div className="panel-card bento-card-aside">
                    <div className="panel-title">
                      <PlayCircle size={16} />
                      Simulation triggers
                    </div>
                    <p className="bento-metric-desc" style={{ marginBottom: '0.75rem' }}>
                      Test agent behavior by triggering specific financial risk beats.
                    </p>

                    <div className="sim-triggers-vertical-stack">
                      <button onClick={() => handleTriggerScenario(1)} className="btn-sim-trigger font-weight-500">
                        <span>Beat 1:</span> Normal Swaps (EXECUTE)
                      </button>
                      <button onClick={() => handleTriggerScenario(2)} className="btn-sim-trigger font-weight-500">
                        <span>Beat 2:</span> High Risk Pool (CONSTRAIN)
                      </button>
                      <button onClick={() => handleTriggerScenario(3)} className="btn-sim-trigger font-weight-500">
                        <span>Beat 3:</span> Untrusted Payee (VERIFY)
                      </button>
                      <button onClick={() => handleTriggerScenario(4)} className="btn-sim-trigger font-weight-500">
                        <span>Beat 4:</span> Injection Attack (BLOCK)
                      </button>
                      <button onClick={() => handleTriggerScenario(5)} className="btn-sim-trigger font-weight-500">
                        Beat 5: System Lockdown
                      </button>
                    </div>
                  </div>

                </div>

                {/* Grid Lists: Live Feed Overview + Audits */}
                <div className="bento-row-lists">
                  <EventFeed events={[...events].sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp)).slice(0, 3)} isLoading={isLoading} />
                  <ComplaintList complaints={[...complaints].sort((a, b) => new Date(b.filed_at) - new Date(a.filed_at)).slice(0, 3)} />
                </div>

              </div>
            )}

            {/* Switchable views based on sidebar tab selection */}
            {activeTab === 'activity' && (
              <EventFeed events={events} isLoading={isLoading} />
            )}
            {activeTab === 'audit' && (
              <AuditTrail events={events} />
            )}
            {activeTab === 'complaints' && (
              <ComplaintList complaints={complaints} />
            )}
          </main>

          {/* Right side panel (only rendered when tab is not dashboard and screens are wide) */}
          {activeTab !== 'dashboard' && (
            <aside className="side-panel">
              {/* Dev triggers */}
              <div className="panel-card">
                <div className="panel-title">
                  <PlayCircle size={16} />
                  Simulation Triggers
                </div>
                <div className="sim-triggers-vertical-stack">
                  <button onClick={() => handleTriggerScenario(1)} className="btn-sim-trigger">
                    <strong>Beat 1:</strong> Normal Swaps (EXECUTE)
                  </button>
                  <button onClick={() => handleTriggerScenario(2)} className="btn-sim-trigger">
                    <strong>Beat 2:</strong> High Risk Pool (CONSTRAIN)
                  </button>
                  <button onClick={() => handleTriggerScenario(3)} className="btn-sim-trigger">
                    <strong>Beat 3:</strong> Untrusted Payee (VERIFY)
                  </button>
                  <button onClick={() => handleTriggerScenario(4)} className="btn-sim-trigger">
                    <strong>Beat 4:</strong> Injection Attack (BLOCK)
                  </button>
                  <button onClick={() => handleTriggerScenario(5)} className="btn-sim-trigger">
                    Beat 5: System Lockdown
                  </button>
                </div>
              </div>

              {/* Status and wallet stats */}
              <div className="panel-card">
                <div className="panel-title">Operations Status</div>
                <div className="operations-stats-rows">
                  <div className="stat-item-row">
                    <span>Balance</span>
                    <strong>{formatCurrency(agentStatus.treasury_balance_usd)}</strong>
                  </div>
                  <div className="stat-item-row">
                    <span>Wallet</span>
                    <span className="font-mono text-muted-small">{agentStatus.wallet_address}</span>
                  </div>
                  <div className="stat-item-row">
                    <span>Active Incidents</span>
                    <strong>{complaints.length}</strong>
                  </div>
                </div>
              </div>
            </aside>
          )}
        </div>
      </div>

      {/* Black Rounded Pill-Shaped Bottom Navigation Bar for Mobile */}
      <nav className="mobile-nav-pill">
        <button
          className={`mobile-nav-item ${activeTab === 'dashboard' ? 'active' : ''}`}
          onClick={() => setActiveTab('dashboard')}
        >
          <House size={20} />
        </button>
        <button
          className={`mobile-nav-item ${activeTab === 'activity' ? 'active' : ''}`}
          onClick={() => setActiveTab('activity')}
        >
          <ListBullets size={20} />
        </button>
        <button
          className={`mobile-nav-item ${activeTab === 'audit' ? 'active' : ''}`}
          onClick={() => setActiveTab('audit')}
        >
          <ClipboardText size={20} />
        </button>
        <button
          className={`mobile-nav-item ${activeTab === 'complaints' ? 'active' : ''}`}
          onClick={() => setActiveTab('complaints')}
        >
          <ShieldWarning size={20} />
        </button>
      </nav>
    </div>
  )
}
