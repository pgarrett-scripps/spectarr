import { useEffect } from 'react'
import { useBlocker } from 'react-router-dom'
import { ConfirmDialog } from './Dialog'

/** Asks before leaving the page for as long as it is rendered. */
export function LeaveGuard({ title }: { title: string }) {
  const blocker = useBlocker(({ currentLocation, nextLocation }) => currentLocation.pathname !== nextLocation.pathname)
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [])
  if (blocker.state === 'unblocked') return null
  // Confirming never settles, because the dialog's own close would cancel the navigation.
  return <ConfirmDialog title={title} action="Leave page" onConfirm={() => new Promise(() => blocker.proceed?.())} onClose={() => blocker.reset?.()} />
}
