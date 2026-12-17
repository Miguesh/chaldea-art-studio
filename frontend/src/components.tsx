import { CircleAlert, Image as ImageIcon, LoaderCircle } from 'lucide-react'
import { cloneElement, isValidElement, useEffect, useId, useState, type ReactNode } from 'react'
import { api, labels, type Revision, preview } from './api'

export function useData<T>(path: string | null, interval = 0) {
  const [value, setValue] = useState<T>()
  const [error, setError] = useState('')
  const [version, setVersion] = useState(0)
  useEffect(() => {
    if (!path) return
    let active = true
    const update = () => api<T>(path).then(result => {
      if (active) { setValue(result); setError('') }
    }).catch((reason: Error) => { if (active) setError(reason.message) })
    void update()
    const timer = interval ? window.setInterval(update, interval) : undefined
    return () => { active = false; window.clearInterval(timer) }
  }, [path, interval, version])
  return { value, error, refresh: () => setVersion(current => current + 1) }
}

export function Status({ state }: { state: string }) {
  return <span className={`status status-${state}`}><i />{labels[state] ?? state}</span>
}

export function Field({ name, children, wide }: { name: string; children: ReactNode; wide?: boolean }) {
  const id = useId()
  const control = isValidElement<{ id: string }>(children) && children.type !== 'div'
  return <div className={wide ? 'field wide' : 'field'}>
    {control ? <label htmlFor={id}>{name}</label> : <span>{name}</span>}
    {control ? cloneElement(children, { id }) : children}
  </div>
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty"><ImageIcon size={28} aria-hidden />{children}</div>
}

export function Feedback({ error, loading }: { error?: string; loading?: boolean }) {
  if (error) return <div className="feedback error" role="alert"><CircleAlert size={17} /> {error}</div>
  if (loading) return <div className="feedback" role="status"><LoaderCircle className="spin" size={17} /> Cargando…</div>
  return null
}

export function Artwork({ revision, title }: { revision?: Revision; title: string }) {
  const image = preview(revision)
  return image ? <img src={image.url} alt={title} /> : <Empty>La vista previa aparecerá al terminar un trabajo.</Empty>
}

