import { ArrowDownToLine, ArrowUpRight, Check, GitCompareArrows, Link2, Search, Star, Upload, X } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { api, categories, labels, master, preview, size, thumbnail, write, type Asset, type Category,
  type Collection, type Project, type Revision, type ReviewState, type Settings } from './api'
import { Artwork, Empty, Feedback, Field, Status, useData } from './components'

const pageSize = 48

interface OfficialReference {
  id: string
  title: string
  source_url: string
  provenance: string
  region: string
}

function OfficialReferences({ projects }: { projects: Project[] }) {
  const list = useData<OfficialReference[]>('/studio/official-references')
  const [adding, setAdding] = useState(false)
  const [error, setError] = useState('')
  return <section className="panel references">
    <div className="panel-header"><div className="icon-box"><Link2 size={19} /></div>
      <h2>Referencias oficiales</h2><button className="secondary push" onClick={() => setAdding(!adding)}>
        Registrar referencia</button></div>
    <div className="form-panel">
      <Feedback error={error || list.error} />
      {adding && <form className="form-grid" onSubmit={async e => {
        e.preventDefault()
        setError('')
        const data = new FormData(e.currentTarget)
        try {
          await write('/official-references', 'POST', { ...Object.fromEntries(data),
            usage_notes: data.get('usage_notes') || null, source_entity_id: data.get('source_entity_id') || null })
          setAdding(false)
          list.refresh()
        } catch (reason) { setError((reason as Error).message) }
      }}>
        <Field name="Título de referencia"><input name="title" required /></Field>
        <Field name="Proyecto de referencia"><select name="project_id" defaultValue="studio">
          {projects.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}</select></Field>
        <Field name="URL de origen" wide><input name="source_url" type="url" required /></Field>
        <Field name="Procedencia documentada" wide><input name="provenance" required /></Field>
        <Field name="ID de entidad de origen"><input name="source_entity_id" /></Field>
        <Field name="Región"><input name="region" defaultValue="global" required /></Field>
        <Field name="Condiciones de uso" wide><input name="usage_notes" /></Field>
        <div className="wide"><button className="primary">Guardar referencia</button></div>
      </form>}
      {list.value?.length === 0 && <p className="muted">Todavía no hay fuentes registradas.</p>}
      {!!list.value?.length && <ul className="item-list">{list.value.map(item =>
        <li key={item.id}><a href={item.source_url} target="_blank" rel="noreferrer">{item.title} ↗</a>
          <span>{item.region} · {item.provenance}</span></li>)}</ul>}
    </div>
  </section>
}

export function Library({ selectedCategory, projects, collections, refreshKey, reviewMode, onOpen, onChange }: {
  selectedCategory: Category | ''; projects: Project[]; collections: Collection[]; refreshKey: number;
  reviewMode: boolean; onOpen: (asset: Asset, revision?: Revision) => void; onChange: () => void
}) {
  const [query, setQuery] = useState('')
  const [favorites, setFavorites] = useState(false)
  const [tag, setTag] = useState('')
  const [category, setCategory] = useState<Category | ''>('')
  const [collection, setCollection] = useState('')
  const [review, setReview] = useState<ReviewState>('pending')
  const [offset, setOffset] = useState(0)
  const [showImport, setShowImport] = useState(false)
  const [selected, setSelected] = useState<{asset: Asset; revision: Revision}[]>([])
  const params = new URLSearchParams({ limit: String(pageSize), offset: String(offset), q: query, tag,
    favorites: String(favorites) })
  if (selectedCategory || category) params.set('category', selectedCategory || category)
  if (collection) params.set('collection_id', collection)
  if (reviewMode) params.set('review', review)
  const data = useData<Asset[]>(`/studio/assets?${params}&refresh=${refreshKey}`)
  const artwork = (data.value ?? []).flatMap(asset => asset.revisions.map(revision => ({ asset, revision })))
  const change = () => { setOffset(0); setSelected([]) }

  return <>
    <div className="toolbar">
      <label className="search"><Search size={17} aria-hidden /><input aria-label="Buscar obras" placeholder="Buscar obras…"
        value={query} onChange={e => { setQuery(e.target.value); change() }} /></label>
      {!selectedCategory && <select aria-label="Filtrar biblioteca" value={category} onChange={e =>
        { setCategory(e.target.value as Category | ''); setCollection(''); change() }}>
        <option value="">Todas las bibliotecas</option>
        {Object.entries(categories).map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select>}
      {reviewMode ? <select aria-label="Estado de revisión" value={review} onChange={e =>
        { setReview(e.target.value as ReviewState); change() }}>
        {(['pending', 'approved', 'rejected', 'archived'] as const).map(item => <option key={item}
          value={item}>{labels[item]}</option>)}</select> : <>
        <select aria-label="Filtrar colección" value={collection} onChange={e => { setCollection(e.target.value); change() }}>
          <option value="">Todas las colecciones</option>
          {collections.filter(item => !(selectedCategory || category) || item.category === (selectedCategory || category))
            .map(item => <option value={item.id} key={item.id}>{item.name}</option>)}
        </select>
        <input className="filter-input" aria-label="Filtrar etiqueta" placeholder="Etiqueta exacta" value={tag}
          onChange={e => { setTag(e.target.value); change() }} />
        <button className={favorites ? 'secondary active' : 'secondary'} aria-pressed={favorites}
          onClick={() => { setFavorites(!favorites); change() }}><Star size={16} /> Favoritas</button>
        <button className="primary push" onClick={() => setShowImport(!showImport)}><Upload size={16} /> Importar imagen</button>
      </>}
    </div>
    {showImport && <ImportAsset projects={projects} category={selectedCategory || category} onFinish={asset =>
      { setShowImport(false); onChange(); onOpen(asset) }} />}
    {!reviewMode && (selectedCategory || category) === 'official_assets' && <OfficialReferences projects={projects} />}
    <Feedback error={data.error} loading={!data.value && !data.error} />
    {reviewMode && selected.length > 0 && <section className="panel comparison">
      <div className="panel-header"><GitCompareArrows size={20} /><h2>Comparar revisiones</h2>
        <button className="icon-button push" aria-label="Limpiar comparación" onClick={() => setSelected([])}><X size={17} /></button></div>
      <div className="comparison-grid">{selected.map(({ asset, revision }) =>
        <div key={revision.id} className="comparison-item">
          <button className="artwork-button" onClick={() => onOpen(asset, revision)}><Artwork revision={revision} title={asset.title} /></button>
          <div>{asset.title} <span className="muted">· v{revision.number}</span></div></div>)}
        {selected.length === 1 && <Empty>Selecciona otra revisión para compararlas.</Empty>}
      </div>
    </section>}
    {data.value?.length === 0 && <section className="panel"><Empty>
      {reviewMode ? 'No hay revisiones con este estado.' : 'No hay obras que coincidan con estos filtros.'}</Empty></section>}
    {artwork.length > 0 && <div className="art-grid">{artwork.map(({ asset, revision }) => {
      const thumb = thumbnail(revision)
      const checked = selected.some(item => item.revision.id === revision.id)
      return <article className="art-card" key={revision.id}>
        <button className="artwork-button" onClick={() => onOpen(asset, revision)}>
          {thumb ? <img loading="lazy" src={thumb.url} alt={asset.title} /> : <Empty>Vista no disponible</Empty>}
        </button>
        <div className="art-card-copy"><div className="small muted">{categories[asset.category]}</div>
          <button className="plain art-title" onClick={() => onOpen(asset, revision)}>{asset.title}</button>
          <div className="meta-line"><Status state={revision.review} /><span>v{revision.number}</span></div>
          {reviewMode && <button className="secondary" aria-pressed={checked} onClick={() =>
            setSelected(checked ? selected.filter(item => item.revision.id !== revision.id)
              : [...selected.slice(-1), { asset, revision }])}>{checked ? <Check size={15} /> : <GitCompareArrows size={15} />} Comparar</button>}
        </div>
      </article>
    })}</div>}
    {(offset > 0 || (data.value?.length ?? 0) >= pageSize) && <div className="toolbar paging">
      <button className="secondary" disabled={offset === 0} onClick={() => setOffset(offset - pageSize)}>Anterior</button>
      <span className="muted">Página {offset / pageSize + 1}</span>
      <button className="secondary" disabled={(data.value?.length ?? 0) < pageSize}
        onClick={() => setOffset(offset + pageSize)}>Siguiente</button></div>}
  </>
}

function ImportAsset({ projects, category, onFinish, replacement }: {
  projects: Project[]; category: Category | ''; onFinish: (asset: Asset) => void; replacement?: Asset
}) {
  const [value, setValue] = useState<Category>(category || 'composition_assets')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  return <form className="panel form-panel import-form" onSubmit={async e => {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      const data = new FormData(e.currentTarget)
      data.set('source', value === 'official_assets' ? 'official' : 'user_supplied')
      if (replacement) data.set('replacement_id', replacement.id)
      const asset = await api<Asset>('/studio/assets/import', { method: 'POST', body: data })
      onFinish(asset)
    } catch (reason) { setError((reason as Error).message) } finally { setBusy(false) }
  }}>
    <h2>{replacement ? 'Importar revisión' : 'Importar imagen'}</h2>
    <div className="form-grid">
      <Field name="Título"><input name="title" required maxLength={160} defaultValue={replacement?.title} /></Field>
      <Field name="Archivo PNG, JPEG o WebP"><input type="file" name="image" required accept="image/png,image/jpeg,image/webp" /></Field>
      <Field name="Proyecto"><select name="project_id" defaultValue={replacement?.project_id ?? 'studio'}>
        {(replacement ? projects.filter(item => item.id === replacement.project_id) : projects)
          .map(item => <option key={item.id} value={item.id}>{item.title}</option>)}</select></Field>
      <Field name="Biblioteca"><select name="category" value={value} onChange={e => setValue(e.target.value as Category)}>
        {Object.entries(categories).filter(([key]) => !replacement || key === replacement.category)
          .map(([key, name]) => <option key={key} value={key}>{name}</option>)}</select></Field>
      <Field name="Origen y procedencia" wide><input name="origin" required={value === 'official_assets'}
        placeholder="Fuente autorizada y condiciones aplicables" /></Field>
      {value === 'composition_assets' && <label className="check"><input type="checkbox" name="require_alpha"
        value="true" /> Exigir transparencia</label>}
    </div>
    <Feedback error={error} /><button className="primary" disabled={busy}><Upload size={16} /> Guardar imagen</button>
  </form>
}

export function Inspector({ asset, revisionId, collections, projects, settings, onClose, onChange, onRegenerate }: {
  asset: Asset; revisionId?: string; collections: Collection[]; projects: Project[]; settings?: Settings;
  onClose: () => void; onChange: () => void; onRegenerate: (asset: Asset) => void
}) {
  const data = useData<Asset>(`/studio/assets/${asset.id}`)
  const current = data.value ?? asset
  const [selected, setSelected] = useState(revisionId)
  const revision = current.revisions.find(item => item.id === selected)
    ?? current.revisions.find(item => item.number === current.preferred_revision) ?? current.revisions[0]
  const original = master(revision)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [replace, setReplace] = useState(false)
  const [note, setNote] = useState('')
  const states = { pending: ['approved', 'rejected', 'archived'], approved: ['pending', 'archived'],
    rejected: ['pending', 'archived'], archived: ['pending'] } as const
  async function update(path: string, method: 'POST' | 'PATCH', body?: unknown) {
    setBusy(true)
    setError('')
    try {
      const result = await write<Revision>(path, method, body)
      const syncError = (result as unknown as { sync_error?: string }).sync_error
      if (syncError) setError(syncError)
      data.refresh()
      onChange()
    } catch (reason) { setError((reason as Error).message) } finally { setBusy(false) }
  }

  function editMetadata(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    void update(`/assets/${current.id}`, 'PATCH', {
      title: form.get('title'), description: form.get('description'), collection_id: form.get('collection') || null,
      source_entity_id: form.get('entity') || null, region: form.get('region') || null,
      tags: String(form.get('tags')).split(',').map(tag => tag.trim()).filter(Boolean),
    })
  }
  return <div className="overlay" onClick={e => { if (e.target === e.currentTarget) onClose() }}>
    <section className="inspector panel" aria-modal="true" role="dialog" aria-label="Detalle de obra">
      <div className="panel-header"><div><div className="small muted">{categories[current.category]}</div><h2>{current.title}</h2></div>
        <button className="icon-button push" autoFocus aria-label="Cerrar detalle" onClick={onClose}><X size={23} /></button></div>
      <div className="inspector-body">
        <div className="inspect-visual">
          {preview(revision) && <Artwork revision={revision} title={current.title} />}
          {original && <div className="media-actions"><span>{original.width} × {original.height} · {size(original.bytes)}</span>
            <a className="secondary" href={original.url} target="_blank" rel="noreferrer">Ver original <ArrowUpRight size={16} /></a>
            <a className="icon-button" href={original.url} download title="Descargar maestro"><ArrowDownToLine size={18} /></a></div>}
        </div>
        <div className="inspect-details">
          <Feedback error={error || data.error} />
          <div className="toolbar compact"><Status state={revision.review} /><Status state={revision.publication} />
            <button className="icon-button push" aria-pressed={current.favorite} title="Marcar favorita" onClick={() =>
              void update(`/assets/${current.id}`, 'PATCH', { favorite: !current.favorite })}><Star size={18} fill={current.favorite ? 'currentColor' : 'none'} /></button>
          </div>
          <Field name="Revisión"><select value={revision.id} onChange={e => setSelected(e.target.value)}>
            {current.revisions.map(item => <option key={item.id} value={item.id}>v{item.number} · {labels[item.review]}
              {item.number === current.preferred_revision && ' (preferida)'}</option>)}</select></Field>
          {revision.number !== current.preferred_revision && <button className="secondary" disabled={busy} onClick={() =>
            void update(`/assets/${current.id}`, 'PATCH', { preferred_revision: revision.number })}>Elegir revisión preferida</button>}
          <Field name="Nota de revisión"><input value={note} onChange={e => setNote(e.target.value)} /></Field>
          <div className="action-row">{revision.publication === 'private' && states[revision.review].map(state =>
            <button key={state} className={state === 'approved' ? 'primary' : 'secondary'} disabled={busy} onClick={() =>
              void update(`/revisions/${revision.id}/review`, 'POST', { state, note: note || null })}>
              {{ approved: 'Aprobar', rejected: 'Rechazar', archived: 'Archivar', pending: 'Reabrir revisión' }[state]}</button>)}</div>
          {revision.provenance.parameters && <button className="secondary" onClick={() =>
            onRegenerate({ ...current, revisions: [revision] })}>Modificar prompt y regenerar</button>}
          {current.source_type !== 'generated' && <button className="secondary" onClick={() => setReplace(!replace)}>Importar una revisión</button>}
          {replace && <ImportAsset projects={projects} category={current.category} replacement={current}
            onFinish={next => { setSelected(next.revisions[0].id); setReplace(false); data.refresh(); onChange() }} />}
          <details><summary>Metadatos y colección</summary>
            <form className="detail-fields" key={JSON.stringify([current.title, current.tags, current.collection_id])} onSubmit={editMetadata}>
              <Field name="Título"><input name="title" defaultValue={current.title} required /></Field>
              <Field name="Descripción"><textarea name="description" defaultValue={current.description} rows={2} /></Field>
              <Field name="Etiquetas separadas por comas"><input name="tags" defaultValue={current.tags.join(', ')} /></Field>
              <Field name="Colección"><select name="collection" defaultValue={current.collection_id ?? ''}>
                <option value="">Sin colección</option>{collections.filter(item => item.category === current.category &&
                  item.project_id === current.project_id).map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></Field>
              <Field name="ID de entidad de origen"><input name="entity" defaultValue={current.source_entity_id ?? ''} /></Field>
              <Field name="Región de origen"><input name="region" defaultValue={current.region ?? ''} /></Field>
              <button className="secondary" disabled={busy}>Guardar metadatos</button>
            </form></details>
          <details><summary>Procedencia y parámetros</summary><pre>{JSON.stringify(revision.provenance, null, 2)}</pre></details>
          <details><summary>Derechos y distribución</summary>
            <form className="detail-fields" key={revision.id} onSubmit={e => {
              e.preventDefault()
              const fields = new FormData(e.currentTarget)
              void update(`/revisions/${revision.id}/rights`, 'POST', { rights: fields.get('rights'),
                evidence: fields.get('evidence') || null })
            }}>
              <Field name="Derechos"><select name="rights" defaultValue={revision.rights}>
                <option value="unknown">Sin verificar</option><option value="private">Uso privado</option>
                <option value="verified_distribution">Distribución verificada</option></select></Field>
              <Field name="Evidencia de derechos"><textarea name="evidence" rows={2} defaultValue={revision.rights_evidence ?? ''} /></Field>
              <button className="secondary" disabled={busy || revision.publication === 'published'}>Guardar derechos</button>
            </form>
            {settings?.storage.publishing_configured && <button className="secondary"
              disabled={busy || (revision.publication !== 'published' &&
                (revision.review !== 'approved' || revision.rights !== 'verified_distribution'))} onClick={() =>
                void update(`/revisions/${revision.id}/publication`, 'POST', { publish: revision.publication !== 'published' })}>
              {revision.publication === 'published' ? 'Retirar publicación' : 'Publicar derivados'}</button>}
          </details>
          <details><summary>Archivos e integridad</summary><div className="detail-fields">
            {revision.media.map(item => <div className="file-info" key={item.id}><div><strong>{item.role}</strong>
              <span className="muted"> · {item.width} × {item.height} · {size(item.bytes)}{item.alpha && ' · Alfa'}</span>
              <code>{item.sha256}</code></div>
              {settings?.storage.private_remote_configured && <button className="secondary" disabled={busy}
                onClick={() => void update(`/media/${item.id}/sync`, 'POST')}>
                {item.remote_verified ? 'Verificar remoto' : 'Sincronizar'}</button>}</div>)}</div></details>
        </div>
      </div>
    </section>
  </div>
}

