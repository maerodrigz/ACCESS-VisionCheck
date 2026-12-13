import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { CheckCheck, Loader2, Megaphone, Search, Trash2 } from 'lucide-react'
import {
  clearReadNotifications,
  fetchNotifications,
  markAllNotificationsRead,
  markNotificationRead,
} from '../api/notifications'
import { AdminConfirmDialog } from '../components/AdminConfirmDialog'
import { AdminErrorBanner } from '../components/AdminAlert'
import { AdminFeatureHeader } from '../components/AdminFeatureHeader'
import { FEATURE_HEADERS } from '../lib/featureHeaders'
import { MemberAnnouncementDialog } from '../components/notifications/BroadcastAnnouncementDialog'
import { NotificationsTable } from '../components/notifications/NotificationsTable'
import { useToast } from '../context/ToastContext'
import {
  pageToolbarBtnClass,
  pageToolbarPrimaryBtnClass,
  PageToolbarRefreshButton,
} from '../components/PageToolbar'
import { emitNotificationsChanged } from '../lib/notificationEvents'
import {
  categoryLabel,
  matchesNotificationFilter,
  parseNotification,
  type AdminNotification,
  type NotificationFilterChip,
} from '../lib/notifications'

const FILTER_CHIPS: { id: NotificationFilterChip; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'unread', label: 'Unread' },
  { id: 'requests', label: 'Requests' },
  { id: 'members', label: 'Members' },
  { id: 'media', label: 'Media' },
  { id: 'integrity', label: 'Integrity' },
  { id: 'feedback', label: 'Feedback' },
  { id: 'system', label: 'System' },
]

function timelineGroup(d: Date | null): 'today' | 'yesterday' | 'earlier' {
  if (!d) return 'earlier'
  const now = new Date()
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const day = new Date(d.getFullYear(), d.getMonth(), d.getDate())
  const diff = today.getTime() - day.getTime()
  if (diff === 0) return 'today'
  if (diff === 86400000) return 'yesterday'
  return 'earlier'
}

export function NotificationCenterPage() {
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const { showToast } = useToast()
  const [items, setItems] = useState<AdminNotification[]>([])
  const [showAnnouncement, setShowAnnouncement] = useState(false)
  const [confirmClearRead, setConfirmClearRead] = useState(false)
  const [chip, setChip] = useState<NotificationFilterChip>('unread')
  const [search, setSearch] = useState(() => searchParams.get('q') ?? '')
  const [loading, setLoading] = useState(true)
  const [markAllBusy, setMarkAllBusy] = useState(false)
  const [clearBusy, setClearBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const raw = await fetchNotifications()
      setItems(
        raw
          .map(parseNotification)
          .sort((a, b) => (b.createdAt?.getTime() ?? 0) - (a.createdAt?.getTime() ?? 0)),
      )
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load notifications')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  useEffect(() => {
    const q = searchParams.get('q') ?? ''
    setSearch(q)
    if (q.trim()) setChip('all')
  }, [searchParams])

  function updateNotificationSearch(next: string) {
    setSearch(next)
    const trimmed = next.trim()
    if (trimmed) {
      setChip('all')
      setSearchParams({ q: trimmed }, { replace: true })
    } else {
      setSearchParams({}, { replace: true })
    }
  }

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    return items.filter((n) => {
      if (!matchesNotificationFilter(n, chip)) return false
      if (!q) return true
      return (
        n.title.toLowerCase().includes(q) ||
        n.message.toLowerCase().includes(q) ||
        categoryLabel(n.category).toLowerCase().includes(q)
      )
    })
  }, [items, chip, search])

  const chipCounts = useMemo(() => {
    const counts = {} as Record<NotificationFilterChip, number>
    for (const c of FILTER_CHIPS) {
      counts[c.id] = items.filter((n) => matchesNotificationFilter(n, c.id)).length
    }
    return counts
  }, [items])

  const unread = items.filter((n) => n.unread).length
  const readCount = items.filter((n) => !n.unread).length
  const highPriority = items.filter((n) => n.priority === 'high').length
  const todayCount = items.filter((n) => timelineGroup(n.createdAt) === 'today').length
  const actionBusy = markAllBusy || clearBusy

  async function handleOpen(n: AdminNotification) {
    if (n.unread && n.id > 0) {
      try {
        await markNotificationRead(n.id)
        setItems((prev) => prev.map((x) => (x.id === n.id ? { ...x, unread: false } : x)))
        emitNotificationsChanged()
      } catch {
        /* continue navigation */
      }
    }
    navigate(n.route)
  }

  async function handleMarkAllRead() {
    if (markAllBusy || unread === 0) return
    setMarkAllBusy(true)
    try {
      await markAllNotificationsRead()
      setItems((prev) => prev.map((n) => ({ ...n, unread: false })))
      emitNotificationsChanged()
      showToast('All notifications marked as read', 'success')
    } catch (e) {
      showToast(e instanceof Error ? e.message : 'Could not mark notifications as read', 'error')
    } finally {
      setMarkAllBusy(false)
    }
  }

  async function handleConfirmClearRead() {
    if (clearBusy || readCount === 0) return
    setClearBusy(true)
    try {
      await clearReadNotifications()
      setItems((prev) => prev.filter((n) => n.unread))
      emitNotificationsChanged()
      setConfirmClearRead(false)
      showToast('Cleared read notifications from inbox', 'success')
    } catch (e) {
      showToast(e instanceof Error ? e.message : 'Could not clear read notifications', 'error')
    } finally {
      setClearBusy(false)
    }
  }

  return (
    <div className="space-y-5 pb-8">
      <AdminFeatureHeader
        icon={FEATURE_HEADERS.notifications.icon}
        title={FEATURE_HEADERS.notifications.title}
        description={FEATURE_HEADERS.notifications.description}
        backTo="/"
        actions={
          <>
            <button
              type="button"
              onClick={() => setShowAnnouncement(true)}
              className={pageToolbarPrimaryBtnClass}
            >
              <Megaphone size={18} strokeWidth={2.25} />
              New announcement
            </button>
            <PageToolbarRefreshButton onClick={load} disabled={loading} loading={loading} />
          </>
        }
      />

      {error && <AdminErrorBanner>{error}</AdminErrorBanner>}

      <div className="flex flex-wrap gap-2">
        {FILTER_CHIPS.map((f) => (
          <button
            key={f.id}
            type="button"
            onClick={() => setChip(f.id)}
            className={[
              'rounded-full px-4 py-1.5 text-xs font-bold transition',
              chip === f.id
                ? 'bg-[var(--color-accent-blue)] text-white'
                : 'border border-[var(--color-border)] bg-[var(--color-surface)] text-[var(--color-text-secondary)] hover:bg-[var(--color-surface-hover)]',
            ].join(' ')}
          >
            {f.label} ({chipCounts[f.id] ?? 0})
          </button>
        ))}
      </div>

      <div className="flex flex-col gap-2 rounded-[var(--card-radius)] border border-[var(--color-border)] bg-[var(--color-surface)] p-3 md:p-4">
        <div className="relative min-w-0 flex-1">
          <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-[var(--color-text-muted)]" />
          <input
            type="search"
            value={search}
            onChange={(e) => updateNotificationSearch(e.target.value)}
            placeholder="Search notifications…"
            className="admin-input w-full rounded-xl py-2 pl-9 pr-3 text-sm"
            aria-label="Search notifications"
          />
        </div>
        <p className="text-xs text-[var(--color-text-muted)]">
          {items.length} total · {unread} unread · {highPriority} high priority · {todayCount} today
        </p>
      </div>

      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-2">
          <h2 className="text-sm font-bold text-[var(--color-text-primary)]">Inbox</h2>
          <span className="rounded-full bg-[var(--color-surface-muted)] px-2 py-0.5 text-[10px] font-bold text-[var(--color-text-secondary)]">
            {filtered.length} alert{filtered.length === 1 ? '' : 's'}
          </span>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            disabled={actionBusy || unread === 0}
            onClick={() => void handleMarkAllRead()}
            className={`${pageToolbarBtnClass} disabled:opacity-50`}
          >
            {markAllBusy ? <Loader2 size={16} className="animate-spin" /> : <CheckCheck size={16} />}
            Mark All as Read
          </button>
          <button
            type="button"
            disabled={actionBusy || readCount === 0}
            onClick={() => setConfirmClearRead(true)}
            className={`${pageToolbarBtnClass} disabled:opacity-50`}
          >
            {clearBusy ? <Loader2 size={16} className="animate-spin" /> : <Trash2 size={16} />}
            Clear Read Notifications
          </button>
        </div>
      </div>

      {loading && items.length === 0 ? (
        <div className="flex justify-center py-16">
          <Loader2 size={28} className="animate-spin text-[var(--color-accent-blue)]" />
        </div>
      ) : filtered.length === 0 ? (
        <NotificationsTable items={[]} onOpen={handleOpen} />
      ) : (
        <NotificationsTable items={filtered} onOpen={handleOpen} />
      )}

      <AdminConfirmDialog
        open={confirmClearRead}
        title="Clear read notifications?"
        message="Read notifications will be removed from your Inbox. Unread alerts stay. Notification records are kept for audit history."
        confirmLabel="Clear read"
        tone="danger"
        loading={clearBusy}
        onCancel={() => {
          if (!clearBusy) setConfirmClearRead(false)
        }}
        onConfirm={() => void handleConfirmClearRead()}
      />

      <MemberAnnouncementDialog
        open={showAnnouncement}
        onClose={() => setShowAnnouncement(false)}
        onSent={() => showToast('Announcement sent to members', 'success')}
      />
    </div>
  )
}
