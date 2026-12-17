import { ChevronLeft, ChevronRight, Check, LayoutList, X } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, size, type Job, type Media } from './api'
import { Feedback, Field, Status, useData } from './components'

const root = '/studio/craft-essences'
const stages: Record<string, string> = {
  available: 'Disponible', blocked: 'Excluido o bloqueado', analysis_queued: 'Análisis en cola', analyzing: 'Analizando original',
  brief_ready: 'Brief listo', brief_held: 'Brief listo para solicitar generación',
  reanalysis_queued: 'Nuevo análisis en cola', reanalyzing: 'Volviendo a analizar', reanalysis_failed: 'Falló el nuevo análisis',
  generating: 'Generando', sync: 'Verificando R2', review: 'Por revisar',
  approved: 'Aprobado', rejected: 'Rechazado', analysis_failed: 'Falló el análisis',
  generation_failed: 'Falló la generación', generation_unknown: 'Resultado incierto', sync_failed: 'Falló R2', skipped: 'Omitido',
}
const phases: Record<string, string> = {
  undiscovered: 'Sin inventario', prepared: 'Preparada', analyzing: 'Análisis visual', generating: 'Generación y almacenamiento',
  paused: 'Pausada', review: 'Revisión editorial',
}
interface Campaign {
  phase: string; copies: number | null; identities: number; remaining: number; pilot_limit: number
  inventory: Record<string, number>; pilot: Record<string, number>; error: string | null
}
interface Entry {
  id: string; stage: string; slot: number | null; error: string | null; updated_at: string
  catalog: { catalog_id: number; name: string; number?: number; region: string; rarity?: number;
    category: string; description?: string; catalog_revision: string; reason?: string }
}
interface Attempt {
  id: string; job: Job | null; review?: string; rights?: string; publication?: string; media: Media[]
  storage: { verified?: boolean; bytes?: number; seconds?: number }
}
interface EntryDetail extends Entry {
  original_url: string
  brief?: { id: string; number: number; body: {
    positive_prompt: string; negative_prompt: string; observations: Record<string, unknown>;
    proposal: Record<string, unknown>; review_flags: string[]
  }; provenance: { seconds?: number; model?: {name: string} } } | null
  attempts: Attempt[]
}

function mutate<T>(path: string, payload?: unknown, method = 'POST') {
  return api<T>(root + path, { method, ...(payload !== undefined
    ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) } : {}) })
}

export function CraftEssences() {
  const store = useData<Campaign>(root, 2200)
  const pilot = useData<Entry[]>(root + '/entries', 2200)
  const [active, setActive] = useState('')
  const [filter, setFilter] = useState('')
  const [query, setQuery] = useState('')
  const [picked, setPicked] = useState<number[]>([])
  const [chosenReviews, setChosenReviews] = useState<string[]>([])
  const [mobile, setMobile] = useState(false)
  const [selectedAttempt, setSelectedAttempt] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [reason, setReason] = useState('')
  const [mode, setMode] = useState<'auto' | 'cards' | 'list'>('auto')
  const [includeReviewed, setIncludeReviewed] = useState(false)
  const [backgroundOnly, setBackgroundOnly] = useState(true)
  const [rejectionOpen, setRejectionOpen] = useState(false)
  const [decisions, setDecisions] = useState<Record<string, string>>({})
  const touchStart = useRef<{ x: number; y: number } | undefined>(undefined)
  const campaign = store.value
  const inFlight = campaign?.phase === 'analyzing' || campaign?.phase === 'generating'
  const roster = useData<Entry[]>(campaign?.identities && pilot.value?.length === 0 ? root + '/entries?pilot=false' : null)
  const pending = (pilot.value ?? []).filter(row => row.stage === 'review' && decisions[row.id] !== row.updated_at)
  const guided = mode === 'cards' || (mode === 'auto' && campaign?.phase === 'review')
  const rows = guided
    ? (includeReviewed ? pilot.value ?? [] : pending)
    : (pilot.value ?? []).filter(row => !filter || row.stage === filter)
  const focus = rows.find(entry => entry.id === active) ?? rows[0]
  const current = rows.findIndex(row => row.id === focus?.id)
  const previous = rows[current - 1]?.id
  const following = rows[current + 1]?.id
  const detail = useData<EntryDetail>(focus ? root + '/entries/' + focus.id : null, 2300)
  const entry = detail.value?.id === focus?.id ? detail.value : undefined
  const attempt = (!guided ? entry?.attempts.find(item => item.id === selectedAttempt) : undefined) ?? entry?.attempts[0]
  const candidate = attempt?.media.find(item => item.role === 'web-1536') ?? attempt?.media.find(item => item.role === 'master')
  const original = attempt?.media.find(item => item.role === 'master')
  const options = useMemo(() => (roster.value ?? []).filter(item => item.stage === 'available'
    && item.catalog.name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())), [roster.value, query])

  useEffect(() => { setSelectedAttempt(''); setReason(''); setRejectionOpen(false) }, [focus?.id, guided])
  const move = useCallback((direction: -1 | 1) => {
    const destination = direction === -1 ? previous : following
    if (!busy && destination) setActive(destination)
  }, [busy, previous, following])
  useEffect(() => {
    if (!guided) return
    function onKey(event: KeyboardEvent) {
      if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
      if (event.target instanceof HTMLElement && event.target.closest('input, textarea, select, [contenteditable]')) return
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
      event.preventDefault()
      move(event.key === 'ArrowLeft' ? -1 : 1)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [guided, move])
  function toggle<T>(values: T[], value: T): T[] {
    return values.includes(value) ? values.filter(item => item !== value) : [...values, value]
  }
  async function act(operation: () => Promise<unknown>, message: string) {
    setBusy(true); setError(''); setNotice('')
    try {
      await operation()
      setNotice(message)
      store.refresh(); pilot.refresh(); roster.refresh(); detail.refresh()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'No se pudo completar la acción.')
    } finally { setBusy(false) }
  }
  function decide(action: 'approve' | 'reject', note?: string) {
    if (!entry || !attempt || entry.stage !== 'review' || decisions[entry.id] === entry.updated_at) return
    const index = pending.findIndex(row => row.id === entry.id)
    const destination = includeReviewed ? following : pending[index + 1]?.id ?? pending[index - 1]?.id
    void act(async () => {
      await mutate('/entries/' + entry.id + '/action', { action, note: note ?? null, attempt_id: attempt.id })
      setDecisions(current => ({ ...current, [entry.id]: entry.updated_at }))
      setRejectionOpen(false)
      if (destination) setActive(destination)
    }, action === 'approve' ? 'Aprobado y asignado.' : 'Rechazo registrado.')
  }
  const actions = entry?.stage === 'review' ? ['approve', 'reject', ...(!inFlight ? ['reanalyze'] : [])]
    : !inFlight && entry?.stage === 'generation_unknown' ? ['reconcile']
    : !inFlight && entry?.stage === 'approved' ? ['regenerate']
    : !inFlight && ['rejected', 'brief_held'].includes(entry?.stage ?? '') ? ['regenerate', 'reanalyze']
    : !inFlight && entry?.stage === 'generation_failed' ? ['recover_output', 'retry', 'skip']
    : !inFlight && ['analysis_failed', 'reanalysis_failed', 'sync_failed'].includes(entry?.stage ?? '') ? ['retry', 'skip']
    : !inFlight && entry?.stage === 'brief_ready' ? ['reanalyze'] : []
  const actionLabels: Record<string, string> = {
    approve: 'Aprobar y asignar', reject: 'Rechazar', retry: 'Reintentar etapa', reconcile: 'Consultar historial',
    regenerate: entry?.stage === 'brief_held' ? 'Solicitar generación' : 'Generar reemplazo',
    reanalyze: 'Volver a analizar', skip: 'Omitir',
    recover_output: 'Recuperar salida de ComfyUI',
  }

  return <div className="ce-page">
    {(!guided || !pilot.value?.length) && <section className="panel ce-toolbar">
      <div><h2>Exposición de Craft Essences</h2>
        <p className="muted">{campaign ? phases[campaign.phase] ?? campaign.phase : 'Cargando campaña…'}</p></div>
      <div className="action-row">
        {!!pilot.value?.length && <button className="secondary" onClick={() => setMode('cards')}>
          Abrir revisión rápida</button>}
        <button className="secondary" disabled={busy || inFlight}
          onClick={() => void act(() => mutate('/inventory'), 'Inventario actualizado.')}>Actualizar inventario</button>
        {!!pilot.value?.length && <button className="secondary" disabled={busy || campaign?.phase === 'review'}
          onClick={() => void act(() => mutate('/run/' + (inFlight ? 'pause' : 'resume')),
            inFlight ? 'Pausa solicitada.' : 'Piloto reanudado.')}>{inFlight ? 'Pausar' : 'Iniciar o reanudar piloto'}</button>}
      </div>
      {campaign?.copies != null && <p className="ce-counts">{campaign.copies} copias · {campaign.identities} identidades NA ·
        {' '}{campaign.inventory.eligible ?? 0} elegibles · {campaign.remaining} fuera del piloto</p>}
    </section>}
    <Feedback loading={!campaign && !store.error} error={error || campaign?.error || store.error || pilot.error} />
    {notice && <p role="status" className="muted">{notice}</p>}
    {campaign && pilot.value?.length === 0 && campaign.identities > 0 && <section className="panel ce-toolbar">
      <Field name="Buscar identidades elegibles"><input value={query} onChange={e => setQuery(e.target.value)} /></Field>
      <div className="ce-roster">{options.map(item => <label key={item.id}>
        <input type="checkbox" checked={picked.includes(item.catalog.catalog_id)}
          disabled={!picked.includes(item.catalog.catalog_id) && picked.length === campaign.pilot_limit}
          onChange={() => setPicked(current => toggle(current, item.catalog.catalog_id))} />
        {item.catalog.name} · {item.catalog.catalog_id}</label>)}</div>
      <button className="primary" disabled={busy || picked.length !== campaign.pilot_limit}
        onClick={() => void act(() => mutate('/pilot', { catalog_ids: picked }), 'Piloto seleccionado.')}>
        Guardar selección ({picked.length}/{campaign.pilot_limit})</button>
    </section>}
    {!!pilot.value?.length && <div className={guided ? 'ce-guided' : 'ce-workspace'}>
      {guided ? <section className="panel ce-review-controls" aria-label="Revisión rápida">
        <div className="ce-review-nav">
          <button type="button" className="secondary" disabled={busy || !previous}
            aria-label="Anterior" onClick={() => move(-1)}><ChevronLeft size={20} aria-hidden /> <span>Anterior</span></button>
          <div className="ce-review-count">
            <strong>{rows.length ? `${current + 1} de ${rows.length}` : 'Sin pendientes'}</strong>
            {!!rows.length && <small className="muted">{pending.length} por revisar</small>}
          </div>
          <button type="button" className="secondary" disabled={busy || !following}
            aria-label="Siguiente" onClick={() => move(1)}><span>Siguiente</span> <ChevronRight size={20} aria-hidden /></button>
        </div>
        <div className="ce-review-options">
          <div className="segments" aria-label="Fondos de revisión">
            <button type="button" aria-pressed={!includeReviewed} onClick={() => setIncludeReviewed(false)}>Pendientes</button>
            <button type="button" aria-pressed={includeReviewed} onClick={() => setIncludeReviewed(true)}>Todos</button>
          </div>
          <button className="secondary" type="button" onClick={() => { setFilter(''); setMode('list') }}>
            <LayoutList size={16} aria-hidden /> Abrir lista y detalles</button>
          {entry?.stage === 'review' && attempt && decisions[entry.id] !== entry.updated_at && <div className="ce-review-decisions">
            <button className="secondary ce-reject" type="button" disabled={busy} aria-expanded={rejectionOpen}
              onClick={() => { setRejectionOpen(!rejectionOpen); setReason('') }}><X size={19} aria-hidden /> Rechazar</button>
            <button className="primary ce-approve" type="button" disabled={busy}
              onClick={() => decide('approve')}><Check size={19} aria-hidden /> Aprobar y asignar</button>
          </div>}
        </div>
        {rejectionOpen && entry?.stage === 'review' && <form className="ce-review-reasons" aria-label="Motivo para rechazar"
          onSubmit={event => { event.preventDefault(); if (reason.trim()) decide('reject', reason.trim()) }}>
          <div className="action-row">
            {['Figuras humanas', 'Composición', 'Artefactos'].map(note => <button type="button" className="secondary"
              key={note} disabled={busy} onClick={() => decide('reject', note)}>{note}</button>)}
          </div>
          <div className="ce-review-custom">
            <Field name="Otro motivo"><input value={reason} maxLength={1200} onChange={event => setReason(event.target.value)} /></Field>
            <button type="submit" className="secondary" disabled={busy || !reason.trim()}>Confirmar rechazo</button>
          </div>
        </form>}
      </section> : <section className="panel ce-list" aria-label="Identidades del piloto">
        <Field name="Filtrar por estado"><select value={filter} onChange={e => setFilter(e.target.value)}>
          <option value="">Todos</option>{Object.entries(stages).map(([id, title]) => <option value={id} key={id}>{title}</option>)}
        </select></Field>
        {rows.map(row => <div className="ce-list-row" key={row.id}>
          <button type="button" aria-pressed={focus?.id === row.id} onClick={() => setActive(row.id)}>
            <strong>{row.catalog.name}</strong><small>{stages[row.stage] ?? row.stage}</small>
          </button>
          {row.stage === 'review' && <input type="checkbox" aria-label={'Seleccionar para revisión ' + row.catalog.name}
            checked={chosenReviews.includes(row.id)} onChange={() => setChosenReviews(current => toggle(current, row.id))} />}
        </div>)}
        {chosenReviews.length > 0 && <button className="primary" disabled={busy}
          onClick={() => void act(async () => {
            await mutate('/review', { action: 'approve', entries: chosenReviews }); setChosenReviews([])
          }, 'Revisiones seleccionadas aprobadas y asignadas.')}>Aprobar y asignar seleccionadas ({chosenReviews.length})</button>}
      </section>}
      <div className="ce-editor">
        {!entry && <Feedback loading={!!focus} error={detail.error} />}
        {entry && <>
          <section className="panel ce-preview" onTouchStart={event => {
            if (!guided || (event.target instanceof Element && event.target.closest('button, a, input'))) return
            const point = event.changedTouches[0]
            if (point) touchStart.current = { x: point.clientX, y: point.clientY }
          }} onTouchCancel={() => { touchStart.current = undefined }} onTouchEnd={event => {
            const start = touchStart.current
            const point = event.changedTouches[0]
            touchStart.current = undefined
            if (!guided || !start || !point) return
            const x = point.clientX - start.x
            if (Math.abs(x) >= 55 && Math.abs(x) > Math.abs(point.clientY - start.y) * 1.5) move(x > 0 ? -1 : 1)
          }}>
            <div className="panel-header">
              <div><h2>{entry.catalog.name}</h2>
                <p className="muted">{entry.catalog.region} · {entry.catalog.catalog_id} · {stages[entry.stage] ?? entry.stage}</p></div>
              <div className="segments" aria-label="Vista previa">
                {guided && candidate && <button aria-pressed={backgroundOnly}
                  onClick={() => setBackgroundOnly(true)}>Solo fondo</button>}
                <button aria-pressed={(!guided || !backgroundOnly) && !mobile} onClick={() => { setMobile(false); setBackgroundOnly(false) }}>Escritorio</button>
                <button aria-pressed={(!guided || !backgroundOnly) && mobile} onClick={() => { setMobile(true); setBackgroundOnly(false) }}>Móvil</button>
              </div>
            </div>
            {guided && backgroundOnly && candidate ? <img className="ce-review-backdrop" src={candidate.url}
              alt={'Fondo de ' + entry.catalog.name} draggable={false} /> : <div className={mobile ? 'ce-hero ce-hero-mobile' : 'ce-hero'}>
              {candidate && <img className="ce-backdrop" src={candidate.url} alt="" />}
              <div className="ce-shade" />
              <img className="ce-foreground" src={entry.original_url} alt={'Original de ' + entry.catalog.name} />
              <div className="ce-hero-copy"><p>Craft Essence</p><h3>{entry.catalog.name}</h3>
                <span>{entry.catalog.region} · No. {entry.catalog.number ?? entry.catalog.catalog_id}</span></div>
            </div>}
            <div className="ce-separate">
              <a href={entry.original_url} target="_blank" rel="noreferrer">
                <img src={entry.original_url} alt="" /> Abrir original completo</a>
              {candidate && <a href={original?.url ?? candidate.url} target="_blank" rel="noreferrer">
                <img src={candidate.url} alt="" /> Abrir entorno en resolución completa</a>}
            </div>
          </section>
          {!guided && <section className="panel ce-toolbar">
            <h2>Trabajo y revisión</h2>
            <Feedback error={entry.error ?? undefined} />
            {entry.attempts.length > 1 && <Field name="Revisión de entorno">
              <select value={attempt?.id ?? ''} onChange={e => setSelectedAttempt(e.target.value)}>
                {entry.attempts.map((item, index) => <option value={item.id} key={item.id}>
                  Revisión {entry.attempts.length - index} · {item.job?.state ?? 'pendiente'}</option>)}
              </select>
            </Field>}
            {attempt?.job && <div className="action-row"><Status state={attempt.job.state} />
              {attempt.job.total_steps != null && <small>{attempt.job.current_step ?? 0}/{attempt.job.total_steps} pasos</small>}
              {attempt.job.seconds != null && <small>{attempt.job.seconds}s de generación</small>}
              {attempt.storage.bytes != null && <small>{size(attempt.storage.bytes)} · {attempt.storage.verified ? 'R2 verificado' : 'R2 pendiente'}</small>}
              {attempt.storage.seconds != null && <small>{attempt.storage.seconds}s de almacenamiento</small>}</div>}
            {!!actions.length && <div className="ce-actions">
              {actions.some(action => ['reject', 'skip'].includes(action)) &&
                <Field name="Motivo de rechazo u omisión"><input value={reason} onChange={e => setReason(e.target.value)} /></Field>}
              <div className="action-row">{actions.map(action => <button className="secondary" key={action}
                disabled={busy || (['reject', 'skip'].includes(action) && !reason.trim())
                  || (['approve','reject'].includes(action) && attempt?.id !== entry.attempts[0]?.id)}
                onClick={() => void act(() => mutate('/entries/' + entry.id + '/action', { action, note: reason || null, attempt_id: attempt?.id }),
                  'Decisión registrada.')}>{actionLabels[action]}</button>)}</div>
            </div>}
          </section>}
          {!guided && entry.brief && <section className="panel ce-toolbar">
            <h2>Brief visual · revisión {entry.brief.number}</h2>
            <p className="muted">{entry.brief.provenance.model?.name}
              {entry.brief.provenance.seconds != null && ` · ${entry.brief.provenance.seconds}s de análisis`} · Atlas {entry.catalog.catalog_revision}</p>
            <div className="ce-brief-columns">
              <details><summary>Observaciones del original</summary><pre>{JSON.stringify(entry.brief.body.observations, null, 2)}</pre></details>
              <details><summary>Dirección artística propuesta</summary><pre>{JSON.stringify(entry.brief.body.proposal, null, 2)}</pre></details>
            </div>
            {!!entry.brief.body.review_flags.length && <p className="muted">{entry.brief.body.review_flags.join(' · ')}</p>}
            <form key={entry.brief.id} className="ce-actions" onSubmit={e => {
              e.preventDefault()
              const fields = new FormData(e.currentTarget)
              void act(() => mutate('/entries/' + entry.id + '/brief', {
                ...entry.brief?.body, positive_prompt: fields.get('positive'), negative_prompt: fields.get('negative'),
              }, 'PUT'), 'Nueva revisión del brief guardada.')
            }}>
              <Field name="Prompt positivo"><textarea rows={4} name="positive" defaultValue={entry.brief.body.positive_prompt} required /></Field>
              <Field name="Prompt negativo"><textarea rows={2} name="negative" defaultValue={entry.brief.body.negative_prompt} required /></Field>
              <button type="submit" className="secondary" disabled={busy || ['generating', 'sync', 'analyzing'].includes(entry.stage)}>
                Guardar revisión del brief</button>
            </form>
          </section>}
        </>}
      </div>
    </div>}
  </div>
}

