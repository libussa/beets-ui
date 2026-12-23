import { type ReactNode, useEffect, useRef } from 'react'
import { CircleCheck, Search } from 'lucide-react'

export function Dialog({ children, close }: { children: ReactNode; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  return (
    <dialog
      ref={ref}
      aria-label="Album details"
      onCancel={close}
      onClick={(e) => {
        if (e.target === e.currentTarget) close()
      }}
    >
      <div className="detail">{children}</div>
    </dialog>
  )
}

export function Empty({ search, label }: { search: string; label: string }) {
  return (
    <div className="blank">
      {search ? <Search /> : <CircleCheck />}
      {search ? 'No matching results' : label}
    </div>
  )
}
