import { useEffect, useState } from 'react'
import { Bell, BellRing, Send } from 'lucide-react'
import { post } from './data'

const topics = {
  review: ['Imports that need you', 'No strong match, a possible duplicate, or a failure without another try.'],
  missed: ['Downloads never imported', 'Found later by the check for missed downloads.'],
  imported: ['Automatic imports', 'Each album that went into the library by itself.'],
}
type Topic = keyof typeof topics
const supported = 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window

function remembered(): Topic[] {
  if (!supported || Notification.permission !== 'granted') return []
  return (localStorage.getItem('notify') || '').split(' ').filter((key): key is Topic => key in topics)
}

/** Has the push service of this browser deliver these topics, or none. */
async function subscribe(chosen: Topic[]) {
  if (chosen.length && (await Notification.requestPermission()) !== 'granted') {
    throw Error('This browser blocks notifications from this page. Allow them in its site settings.')
  }
  const { pushManager } = await navigator.serviceWorker.register('/sw.js')
  await navigator.serviceWorker.ready
  const { key } = await (await fetch('/api/push')).json()
  let subscription = await pushManager.getSubscription()
  const bytes = new Uint8Array(subscription?.options.applicationServerKey || [])
  const known = btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=/g, '')
  if (subscription && known !== key) {
    // It belongs to an earlier database of the UI.
    await subscription.unsubscribe()
    subscription = null
  }
  if (!subscription && !chosen.length) return
  subscription ??= await pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key })
  const response = await post('/api/push', { subscription, topics: chosen })
  if (!response.ok) throw Error()
  if (!chosen.length) await subscription.unsubscribe()
}

/** Has the server send one to this browser. Returns what to tell the user. */
async function test() {
  const registration = await navigator.serviceWorker.ready
  const subscription = await registration.pushManager.getSubscription()
  const response = await post('/api/push/test', { endpoint: subscription?.endpoint || '' })
  if (response.ok) return 'Sent. If nothing appears, check the notification settings of your system and browser.'
  if (response.status === 404) throw Error('This browser is no longer registered. Reload the page and try again.')
  throw Error('The push service did not take it. Does the server have access to the internet? Its log says more.')
}

export function Notify() {
  const [chosen, setChosen] = useState(remembered)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [sent, setSent] = useState('')
  useEffect(() => {
    // The browser can replace its address, and the UI can lose its database.
    if (chosen.length) subscribe(chosen).catch(() => setError('Notifications may not arrive. Reload to try again.'))
  }, [])
  async function run(work: () => Promise<void>) {
    setSaving(true)
    setError('')
    setSent('')
    try {
      await work()
    } catch (problem) {
      setError((problem as Error).message || 'This could not be saved. Try again.')
    }
    setSaving(false)
  }
  const choose = (next: Topic[]) =>
    run(async () => {
      await subscribe(next)
      localStorage.setItem('notify', next.join(' '))
      setChosen(next)
    })
  const Icon = chosen.length ? BellRing : Bell
  return (
    <details className="notify">
      <summary className="icon" aria-label="Notifications">
        <Icon size={18} />
      </summary>
      <div className="popup">
        <h3>Notify this browser</h3>
        {supported ? (
          (Object.keys(topics) as Topic[]).map((key) => (
            <label key={key}>
              <input
                type="checkbox"
                checked={chosen.includes(key)}
                disabled={saving}
                onChange={(e) => choose(e.target.checked ? [...chosen, key] : chosen.filter((k) => k !== key))}
              />
              <span>
                {topics[key][0]}
                <small>{topics[key][1]}</small>
              </span>
            </label>
          ))
        ) : (
          <p>
            This needs HTTPS and a browser with push notifications. On an iPhone or iPad, first add this page to the
            home screen and open it from there.
          </p>
        )}
        {chosen.length > 0 && (
          <button className="action" disabled={saving} onClick={() => run(async () => setSent(await test()))}>
            <Send size={14} /> Send a test
          </button>
        )}
        {error && <p role="alert">{error}</p>}
        {sent && <p role="status">{sent}</p>}
        {supported && <p>They arrive while this page is closed, but not while you are using it.</p>}
      </div>
    </details>
  )
}
