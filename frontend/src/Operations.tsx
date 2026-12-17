import { ArrowUpRight, CircleCheck, Database, FolderPlus, HardDrive, Link2, ListOrdered, Plus, RefreshCw, Server, ShieldCheck } from 'lucide-react'
import { useState } from 'react'
import { api, categories, size, write, type Asset, type Assignment, type Collection, type Job,
  type Project, type Settings } from './api'
import { Feedback, Field, Status, useData } from './components'

export function Queue({ jobs, error, refresh, openAsset }: {
  jobs?: Job[]; error: string; refresh: () => void; openAsset: (id: string) => Promise<void>
}) {
  const [mutationError, setMutationError] = useState('')
  const [active, setActive] = useState('')
  const [expanded, setExpanded] = useState<Job>()
  const groups = Map.groupBy(jobs ?? [], job => job.batch_id)
  async function action(job: Job, name: string) {
    setActive(job.id)
    setMutationError('')
    try { await write(`/jobs/${job.id}/${name}`, 'POST'); refresh() }
    catch (reason) { setMutationError((reason as Error).message) }
    finally { setActive('') }
  }
  return <div className="stack">
    <Feedback error={mutationError || error} loading={!jobs && !error} />
    {jobs?.length === 0 && <div className="panel queue-empty"><ListOrdered size={24} /> No hay trabajos registrados.</div>}
    {[...groups].map(([id, group]) => <section className="panel queue-panel" key={id}>
      <div className="panel-header"><ListOrdered size={20} /><div><h2>{group[0].request.title}</h2>
        <p>{group.length} {group.length === 1 ? 'variante' : 'variantes'} · Lote {id.slice(0, 8)}</p></div></div>
      {group.map(job => <div className="job-row" key={job.id}>
        <div><Status state={job.state} /><div className="muted small">Semilla {job.request.seed} · {job.request.steps} pasos
          {job.seconds !== null && ` · ${job.seconds.toFixed(1)} s`}</div></div>
        <div className="job-progress">{job.total_steps !== null && <>
          <progress value={(job.state === 'succeeded' ? job.total_steps : job.current_step) ?? undefined}
            max={job.total_steps} aria-label="Progreso de generación" />
          <span className="small muted">{job.state === 'succeeded' ? job.total_steps : job.current_step}/{job.total_steps}</span></>}
          {job.error && <p className="error-text">{job.error}</p>}</div>
        <div className="action-row">
          {job.asset_id && <button className="secondary" onClick={() => void openAsset(job.asset_id!).catch(
            (reason: Error) => setMutationError(reason.message))}>Ver obra <ArrowUpRight size={15} /></button>}
          {['queued', 'submitted'].includes(job.state) && <button className="secondary"
            disabled={job.id === active} onClick={() => void action(job, 'cancel')}>Cancelar</button>}
          {!job.request.craft_essence && ['failed', 'cancelled', 'interrupted'].includes(job.state) && <button className="secondary"
            disabled={job.id === active} onClick={() => void action(job, 'retry')}>Reintentar</button>}
          {!job.request.craft_essence && job.state === 'unknown' && <button className="secondary" disabled={job.id === active}
            onClick={() => void action(job, 'reconcile')}>Reconciliar</button>}
          {job.request.craft_essence && <a className="secondary" href="#craft-essences">Ver campaña</a>}
          <button className="secondary" onClick={() => setExpanded(expanded?.id === job.id ? undefined : job)}>Detalles</button>
        </div>
      </div>)}
      {expanded && group.some(job => job.id === expanded.id) && <div className="queue-detail">
        <dl><dt>Trabajo</dt><dd>{expanded.id}</dd><dt>Prompt externo</dt><dd>{expanded.external_id ?? 'Pendiente'}</dd>
          <dt>Workflow</dt><dd>{expanded.request.workflow_id} v{expanded.request.workflow_version}</dd>
          <dt>Checkpoint</dt><dd>{expanded.request.checkpoint}</dd><dt>Prompt</dt><dd>{expanded.request.positive}</dd></dl>
      </div>}
    </section>)}
  </div>
}

export function Assignments({ projects, collections, onChange }: {
  projects: Project[]; collections: Collection[]; onChange: () => void
}) {
  const approved = useData<Asset[]>('/studio/assets?review=approved&limit=200')
  const assignments = useData<Assignment[]>('/studio/assignments')
  const [consumer, setConsumer] = useState('')
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [manifest, setManifest] = useState<Record<string, unknown>>()
  const [previewMode, setPreviewMode] = useState<'assets' | 'manifest'>('manifest')
  const [busy, setBusy] = useState(false)
  const revisions = (approved.value ?? []).flatMap(asset => asset.revisions.map(revision => ({ asset, revision })))
  const project = consumer || projects[0]?.id || ''
  async function save(path: string, body: unknown, method: 'POST' | 'PATCH' = 'POST') {
    setError('')
    setMessage('')
    setBusy(true)
    try { await write(path, method, body); assignments.refresh(); onChange(); setManifest(undefined); setMessage('Cambios guardados.') }
    catch (reason) { setError((reason as Error).message) }
    finally { setBusy(false) }
  }
  return <div className="stack">
    <Feedback error={error || assignments.error || approved.error} />
    {message && <div className="feedback success" role="status"><CircleCheck size={17} /> {message}</div>}
    <div className="operation-grid">
      <section className="panel"><div className="panel-header"><div className="icon-box"><Link2 size={19} /></div>
        <div><h2>Asignar una revisión</h2><p>Vincula una obra aprobada a un identificador externo.</p></div></div>
        <form className="form-panel form-grid" onSubmit={e => {
          e.preventDefault()
          const fields = Object.fromEntries(new FormData(e.currentTarget))
          void save('/assignments', { ...fields, priority: Number(fields.priority) })
        }}>
          <Field name="Proyecto consumidor"><select name="consumer_id" required value={project} onChange={e =>
            { setConsumer(e.target.value); setManifest(undefined) }}>
            {projects.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}</select></Field>
          <Field name="Revisión aprobada"><select name="revision_id" required>
            <option value="">Seleccionar revisión</option>{revisions.map(({ asset, revision }) =>
              <option key={revision.id} value={revision.id}>{asset.title} · v{revision.number}</option>)}</select></Field>
          <Field name="Tipo de entidad"><input name="entity_type" placeholder="environment" required pattern="[a-z0-9][a-z0-9_-]*" /></Field>
          <Field name="Identificador de entidad"><input name="entity_id" required placeholder="entorno-001" /></Field>
          <Field name="Región"><input name="region" required defaultValue="global" pattern="[a-z0-9][a-z0-9_-]*" /></Field>
          <Field name="Propósito"><input name="purpose" placeholder="hero-background" required pattern="[a-z0-9][a-z0-9_-]*" /></Field>
          <Field name="Edición visual"><input name="edition" required defaultValue="default" pattern="[a-z0-9][a-z0-9_-]*" /></Field>
          <Field name="Prioridad"><input name="priority" type="number" min={-100} max={100} defaultValue={0} /></Field>
          <div className="wide"><button className="primary" disabled={busy}><Plus size={16} /> Guardar asignación</button></div>
        </form></section>
      <section className="panel"><div className="panel-header"><div className="icon-box"><FolderPlus size={19} /></div>
        <div><h2>Proyectos y colecciones</h2><p>Organiza las bibliotecas por proyecto.</p></div></div>
        <div className="form-panel stack">
          <form className="form-grid" onSubmit={e => { e.preventDefault(); void save('/projects', Object.fromEntries(new FormData(e.currentTarget))) }}>
            <Field name="ID de proyecto"><input name="id" required placeholder="mi-proyecto" pattern="[a-z0-9][a-z0-9_-]*" /></Field>
            <Field name="Nombre del proyecto"><input name="title" required placeholder="Nombre visible" /></Field>
            <div className="wide"><button className="secondary" disabled={busy}>Crear proyecto</button></div>
          </form>
          <form className="form-grid bordered" onSubmit={e =>
            { e.preventDefault(); void save('/collections', Object.fromEntries(new FormData(e.currentTarget))) }}>
            <Field name="Proyecto de colección"><select name="project_id" required>
              {projects.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}</select></Field>
            <Field name="Biblioteca de la colección"><select name="category">
              {Object.entries(categories).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select></Field>
            <Field name="Nombre de colección"><input name="name" required /></Field>
            <div className="wide"><button className="secondary" disabled={busy}>Crear colección</button></div>
          </form>
          {collections.length > 0 && <ul className="item-list">{collections.map(item => <li key={item.id}>{item.name}
            <span>{categories[item.category]}</span></li>)}</ul>}
        </div></section>
    </div>
    <section className="panel">
      <div className="panel-header"><h2>Asignaciones registradas</h2></div>
      {assignments.value?.length === 0 && <p className="form-panel muted">Aún no se han registrado asociaciones.</p>}
      <div className="assignment-list">{assignments.value?.map(item => <div className="assignment-row" key={item.id}>
        <div><strong>{item.entity_id}</strong><span className="small muted">{item.consumer_id} · {item.entity_type} · {item.purpose}</span></div>
        <span>{item.region} · {item.edition}</span>
        <button className="secondary" onClick={() => void save(`/assignments/${item.id}`, { active: !item.active }, 'PATCH')}
          disabled={busy}>{item.active ? 'Desactivar' : 'Reactivar'}</button>
      </div>)}</div>
    </section>
    <section className="panel"><div className="panel-header"><h2>Entrega al consumidor</h2></div><div className="form-panel stack">
      <div className="toolbar compact"><select aria-label="Tipo de vista previa" value={previewMode} onChange={e => {
        setPreviewMode(e.target.value as 'assets' | 'manifest'); setManifest(undefined)
      }}>
        <option value="manifest">Manifiesto publicado</option><option value="assets">Resolución privada local</option>
      </select><button className="secondary" disabled={!project} onClick={() => {
        setError('')
        void api<Record<string, unknown>>(`/consumers/${project}/${previewMode}`).then(setManifest)
          .catch((reason: Error) => setError(reason.message))
      }}>Ver JSON <ArrowUpRight size={15} /></button>
        {manifest && <a className="secondary" href={`/api/v1/consumers/${project}/${previewMode}`}
          download={`${project}-${previewMode}.json`}>Descargar JSON</a>}</div>
      {manifest && <pre>{JSON.stringify(manifest, null, 2)}</pre>}
    </div></section>
  </div>
}

export function Configuration({ settings, error, refresh }: { settings?: Settings; error: string; refresh: () => void }) {
  return <div className="stack"><div className="toolbar"><button className="secondary" onClick={refresh}><RefreshCw size={16} /> Actualizar diagnóstico</button></div>
    <Feedback error={error} loading={!settings && !error} />
    {settings && <div className="operation-grid">
      <section className="panel"><div className="panel-header"><div className="icon-box"><Server size={19} /></div><h2>ComfyUI</h2></div>
        <div className="form-panel"><dl><dt>Estado</dt><dd><span className={`connection ${settings.comfyui.status}`}><i />
          {settings.comfyui.status === 'online' ? 'Conectado' : 'Sin conexión'}</span></dd>
          <dt>Endpoint</dt><dd>{settings.comfyui.url}</dd><dt>Versión</dt><dd>{settings.comfyui.version ?? 'Desconocida'}</dd>
          {settings.comfyui.devices?.map(device => <div className="dl-row" key={device.name}><dt>Dispositivo</dt>
            <dd>{device.name} · {size(device.vram_total)}</dd></div>)}</dl>
          <Feedback error={settings.comfyui.error || settings.comfyui.discovery_error} />
          <h3>Checkpoints descubiertos</h3><ul className="item-list">{settings.models.map(item => <li key={item}>{item}</li>)}</ul>
          {settings.models.length === 0 && <p className="muted">Sin modelos reportados.</p>}
        </div></section>
      <section className="panel"><div className="panel-header"><div className="icon-box"><HardDrive size={19} /></div><h2>Almacenamiento</h2></div>
        <div className="form-panel"><dl><dt>Proveedor primario</dt><dd>{settings.storage.mode}</dd>
          <dt>Maestros y derivados</dt><dd>{size(settings.storage.master_and_derivative_bytes)}</dd>
          <dt>Caché local</dt><dd>{size(settings.storage.cache_bytes)} de {size(settings.storage.cache_budget_bytes)}</dd>
          <dt>Almacenamiento privado S3</dt><dd>{settings.storage.private_remote_configured ? 'Configurado' : 'Sin configurar'}</dd>
          <dt>Publicación CDN</dt><dd>{settings.storage.publishing_configured ? 'Configurada' : 'Sin configurar'}</dd></dl></div></section>
      <section className="panel"><div className="panel-header"><div className="icon-box"><Database size={19} /></div><h2>Registro de workflows</h2></div>
        <div className="form-panel"><ul className="item-list">{settings.workflows.map(item => <li key={`${item.id}-${item.version}`}>
          {item.title} <span>v{item.version} · {categories[item.category]}</span></li>)}</ul>
          <details><summary>Perfiles de modelo</summary><pre>{JSON.stringify(settings.profiles, null, 2)}</pre></details></div></section>
      <section className="panel"><div className="panel-header"><div className="icon-box"><ShieldCheck size={19} /></div><h2>Seguridad</h2></div>
        <div className="form-panel"><dl><dt>Acceso por loopback</dt><dd>{settings.security.loopback_only ? 'Activo' : 'Desactivado'}</dd>
          <dt>Nodos de confianza</dt><dd>{settings.security.trusted_workflows_only ? 'Requeridos' : 'Desactivado'}</dd>
          <dt>Concurrencia de GPU</dt><dd>{settings.security.worker_concurrency} trabajo</dd></dl></div></section>
    </div>}
  </div>
}

