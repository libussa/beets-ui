import { useEffect, useRef, useState } from 'react'

export const labels = {
  needs_review: 'Needs review',
  duplicate: 'Duplicate',
  failed: 'Failed',
  waiting: 'Waiting',
  queued: 'Queued',
  matching: 'Matching',
  importing: 'Importing',
  imported: 'Imported',
}
export type Choice = 'ignored' | 'deferred'
export type Status = keyof typeof labels
export type Step = { status: Status; at: string | null; reason: string | null }
type Metadata = {
  artist: string
  title: string
  year: number | null
  tracks: number | null
  format: string | null
  artwork: string | null
  release_id: string | null
}
export type Album = Metadata & { id: number; added: string | null }
export type AlbumDetails = Album & {
  provider?: string | null // Absent from an older worker
  label: string | null
  catalog: string | null
  country: string | null
  media: string | null
  edition: string | null
  discogs_id: number | null
  folders: string[]
  size: number
  revision: string
  incremental: boolean
  // Absent from an older worker
  missing?: { count: number; notes: string[] } | null
  covered?: boolean
  clutter?: string[]
  items: {
    file: string
    size: number | null
    disc: number | null
    track: number | null
    title: string | null
    artist: string | null
    length: number | null
    format: string | null
    bitrate: number | null
    samplerate: number | null
    bitdepth: number | null
  }[]
}
export type Tags = Record<
  'artist' | 'title' | 'country' | 'label' | 'catalog' | 'media' | 'edition',
  string | null
> & { year: number | null }
export type Track = {
  file: string | null
  title: string | null
  length: number | null
  target: string | null
  target_length: number | null
  index: number | null
  medium: number | null
  medium_index: number | null
  penalties: string[]
}
export type Candidate = Tags & {
  release_id: string | null
  provider: string | null
  url: string | null
  distance: number
  tracks: number | null
  penalties: { name: string; weight: number | null }[]
  mapping: Track[]
  missing: Track[] | null
  extra: Track[] | null
}
export type Job = Metadata &
  Omit<Step, 'at'> & {
    id: string
    source: string
    folders: string[]
    started: string | null
    updated: string | null
    downloaded: string | null
    origin: boolean | null
    tags: Tags | null
    origin_tags: Tags | null
    stored: Tags | null
    recommendation: string | null
    candidates: Candidate[]
    provider: string | null
    unanswered: string | null // The provider that failed during the match
    album_id: number | null
    duplicates: number[]
    decision: string | null
    request: { existing: 'keep' | { album: number } | null } | null
    removal: string | null
    retries: number
    retry_at: string | null
    auto_import: boolean
    history: Step[]
    current: boolean
    acceptable: boolean
    comparable: boolean
    retryable: boolean
    whole: boolean | null
    as_is: { artist: string; title: string; mixed: boolean; unread: number } | null
    set_aside?: { choice: Choice; until: string | null }
  }
export type Removal = Metadata & {
  id: string
  album_id: number
  size: number
  folders: string[]
  left: string[]
  status: 'queued' | 'deleting' | 'deleted' | 'failed'
  reason: string | null
  at: string
}
export type State = {
  demo: boolean
  actions: boolean
  paused: boolean
  // Whether it holds the watcher back. Null when that is not known
  importer: 'held' | 'free' | 'down' | null
  version: string
  // The worker's own watcher. Null when it has none, or that is not known
  watch: { error: null | 'empty' | 'missing' | 'failed' | 'stalled'; folder?: string | null; at?: string | null } | null
  plugins: string | null // The version in Beets. Null when that is not known
  jobs: Job[]
  albums: Album[]
  removals: Removal[]
  health: { last_event: string | null; last_snapshot: string | null; errors: number }
}

export function useFeed() {
  const [data, setData] = useState<State>()
  const [connected, setConnected] = useState(false)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let request: AbortController
    let retry: number
    async function refresh() {
      window.clearTimeout(retry)
      request?.abort()
      request = new AbortController()
      const { signal } = request
      try {
        const response = await fetch('/api/state', { signal, cache: 'no-store' })
        if (!response.ok) throw Error()
        setData(await response.json())
        setFailed(false)
      } catch {
        if (signal.aborted) return
        setFailed(true)
        retry = window.setTimeout(refresh, 5000)
      }
    }
    const stream = new EventSource('/api/events')
    stream.onmessage = () => {
      setConnected(true)
      refresh()
    }
    stream.onerror = () => {
      setConnected(false)
    }
    refresh()
    // Continue checking for changes if an intermediary buffers the event stream.
    const poll = window.setInterval(refresh, 60000)
    return () => {
      request.abort()
      stream.close()
      window.clearTimeout(retry)
      window.clearInterval(poll)
    }
  }, [])
  return { data, connected, failed }
}

/** Runs `look` now and whenever `deps` change. It runs again after the delay it
 * returns, or after `retry` when it throws. */
export function usePoll(
  look: (signal: AbortSignal) => Promise<number | void>,
  retry: number,
  deps: unknown[],
  failed?: () => void,
) {
  useEffect(() => {
    const request = new AbortController()
    const { signal } = request
    let timer: number
    async function run() {
      let delay: number | void
      try {
        delay = await look(signal)
      } catch {
        if (signal.aborted) return
        failed?.()
        delay = retry
      }
      if (delay && !signal.aborted) timer = window.setTimeout(run, delay)
    }
    run()
    return () => {
      request.abort()
      window.clearTimeout(timer)
    }
  }, deps)
}

/** A change, with the header the backend requires for one. */
export function post(url: string, body?: object) {
  return fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Beets-UI': '1' },
    body: body && JSON.stringify(body),
  })
}

/** Asks the importer for work on an album. Returns why it was not taken, or ''. */
export async function refusal(url: string, refused: Record<string, string>, body?: object) {
  try {
    const response = await post(url, body)
    if (response.ok) return ''
    const { detail } = await response.json()
    return refused[detail] || 'The importer cannot do this right now. Try again later.'
  } catch {
    return 'No answer from the importer. Trying again is safe.'
  }
}

/** A ref for the search box that “/” moves to, unless something covers the page. */
export function useSearchKey(covered: unknown) {
  const search = useRef<HTMLInputElement>(null)
  const blocked = !!covered
  useEffect(() => {
    function keyboard(e: KeyboardEvent) {
      if (e.key === '/' && !blocked && !(e.target instanceof HTMLInputElement)) {
        e.preventDefault()
        search.current?.focus()
      }
    }
    window.addEventListener('keydown', keyboard)
    return () => window.removeEventListener('keydown', keyboard)
  }, [blocked])
  return search
}

export function relative(iso: string | null) {
  if (!iso) return 'Unknown'
  const minutes = Math.floor((Date.now() - Date.parse(iso)) / 60000)
  if (minutes < 1) return 'Just now'
  if (minutes < 60) return minutes + 'm ago'
  if (minutes < 1440) return Math.floor(minutes / 60) + 'h ago'
  return Math.floor(minutes / 1440) + 'd ago'
}

export function timestamp(iso: string | null) {
  return iso
    ? new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'medium' })
    : 'Unknown'
}
const LONG = 30 * 60 * 1000
/** Imports that have not reported for so long that they may never end. */
export function stuck(jobs: Job[]) {
  return jobs.filter(
    (job) =>
      job.current &&
      (job.status === 'matching' || job.status === 'importing') &&
      Date.now() - Date.parse(job.updated || '') > LONG,
  )
}
export function attention(job: Job) {
  return ['needs_review', 'duplicate', 'failed'].includes(job.status)
}
/** The request that deleted the album an import added. Beets can use its ID again. */
export function deletion(job: Job, removals: Removal[]) {
  return removals.find(
    (r) => r.album_id === job.album_id && r.status === 'deleted' && Date.parse(r.at) >= Date.parse(job.updated || ''),
  )
}
export function duration(seconds: number | null) {
  if (!seconds) return ''
  const whole = Math.round(seconds)
  return Math.floor(whole / 60) + ':' + String(whole % 60).padStart(2, '0')
}
export function megabytes(bytes: number) {
  return bytes >= 1e9 ? (bytes / 1e9).toFixed(2) + ' GB' : (bytes / 1e6).toFixed(1) + ' MB'
}
export function title(item: Job | Album | Removal) {
  return item.title || ('source' in item && item.source.split('/').pop()) || 'Untitled'
}
export function summary(item: Job | Album) {
  return [item.year, item.format, item.tracks && item.tracks + ' tracks'].filter(Boolean).join(' · ')
}

type Release = { release_id: string | null; provider?: string | null }
/** Whether two releases are one. Null when that cannot be told from their IDs. */
export function same(a: Release, b: Release) {
  const comparable = a.release_id && b.release_id && a.provider && a.provider === b.provider
  return comparable ? a.release_id === b.release_id : null
}

/** The candidate an attempt chose. Two providers can use the same ID. */
export function chosen(job: Job, match: Candidate) {
  return !!job.release_id && match.release_id === job.release_id && (!job.provider || match.provider === job.provider)
}
