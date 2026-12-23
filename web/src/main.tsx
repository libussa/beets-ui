import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { useFeed } from './data'
import { Header, Notices, type Page, pages } from './Header'
import { Browser } from './Browser'
import { Library } from './Library'
import './styles.css'

/** The page, and an album or import to open on it. */
function pageFromHash(): { page: Page; item?: string } {
  const [page, ...rest] = location.hash.slice(1).split('/')
  const item = rest.join('/')
  return page === 'activity' || page === 'library' ? { page, item } : { page: 'inbox', item }
}
function App() {
  const feed = useFeed()
  const [{ page, item }, setPage] = useState(pageFromHash)
  const [, tick] = useState(0)
  useEffect(() => {
    const navigate = () => {
      const next = pageFromHash()
      setPage((last) => {
        // Opening or closing an album keeps the place in the list.
        if (last.page !== next.page) window.scrollTo(0, 0)
        return next
      })
    }
    const closeMenus = (event: Event) => {
      if (event instanceof KeyboardEvent && event.key !== 'Escape') return
      document.querySelectorAll<HTMLDetailsElement>('.sort[open],.health[open],.notify[open]').forEach((menu) => {
        if (event instanceof KeyboardEvent || !menu.contains(event.target as Node)) menu.open = false
      })
    }
    const timer = window.setInterval(() => tick((t) => t + 1), 30000)
    window.addEventListener('hashchange', navigate)
    document.addEventListener('click', closeMenus)
    document.addEventListener('keydown', closeMenus)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('hashchange', navigate)
      document.removeEventListener('click', closeMenus)
      document.removeEventListener('keydown', closeMenus)
    }
  }, [])
  useEffect(() => {
    document.title = pages[page] + ' · beets'
  }, [page])
  return (
    <>
      <Header page={page} feed={feed} />
      {feed.failed && <p role="alert">Cannot refresh the import feed. Retrying…</p>}
      {feed.data && <Notices data={feed.data} />}
      {feed.data ? (
        page === 'library' ? (
          <Library
            data={feed.data}
            album={Number(item?.replace('check/', '')) || undefined}
            checking={!!item?.startsWith('check')}
          />
        ) : (
          <Browser key={page + item} data={feed.data} page={page} item={item} />
        )
      ) : (
        !feed.failed && <p role="status">Loading imports…</p>
      )}
    </>
  )
}
createRoot(document.getElementById('root')!).render(<App />)
