import React from 'react'
import EventCard from './EventCard'
import { List } from '@phosphor-icons/react'

export default function EventFeed({ events, isLoading }) {
  // Sort events newest first
  const sortedEvents = [...events].sort((a, b) => new Date(b.timestamp) - new Date(a.timestamp))

  return (
    <div className="panel-card" style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
      <div className="panel-title">
        <List size={16} />
        Live Event Stream (Newest First)
      </div>

      <div style={{ maxHeight: '600px', overflowY: 'auto', paddingRight: '0.25rem' }}>
        {isLoading && events.length === 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', height: '150px', gap: '0.75rem', color: 'var(--text-secondary)' }}>
            <div style={{ width: '1.5rem', height: '1.5rem', border: '2px solid rgba(255,255,255,0.1)', borderTopColor: 'var(--border-focus)', borderRadius: '50%', animation: 'spin 1s linear infinite' }} />
            <style>{`
              @keyframes spin {
                to { transform: rotate(360deg); }
              }
            `}</style>
            <span style={{ fontSize: '0.85rem' }}>Connecting to SSE Stream...</span>
          </div>
        )}

        {!isLoading && sortedEvents.length === 0 && (
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100px', color: 'var(--text-muted)', fontSize: '0.85rem' }}>
            No security events processed in this session.
          </div>
        )}

        {sortedEvents.map((event) => (
          <EventCard key={event.action_id} event={event} />
        ))}
      </div>
    </div>
  )
}

