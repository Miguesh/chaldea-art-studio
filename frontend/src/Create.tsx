import { ArrowUpRight, ChevronDown, Dice5, Images, Sparkles, Upload } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { api, categories, master, size, write, type Asset, type Estimate, type Generation, type Job, type Project, type Settings } from './api'
import { Artwork, Feedback, Field, Status, useData } from './components'

const fields = [
  ['subject', 'Sujeto'], ['environment', 'Entorno'], ['style', 'Estilo'], ['mood', 'Atmósfera'],
  ['lighting', 'Iluminación'], ['composition', 'Composición'], ['palette', 'Paleta'],
  ['perspective', 'Perspectiva'], ['character_position', 'Posición del personaje'],
  ['viewport', 'Viewport'], ['negative_space', 'Espacio negativo'], ['foreground', 'Primer plano'],
  ['background', 'Fondo'], ['narrative', 'Tema narrativo'], ['excluded', 'Elementos excluidos'],
]

const initial: Generation = {
  title: '', project_id: 'studio', workflow_id: 'environment', workflow_version: 1,
  checkpoint: '', positive: '', negative: '', width: 1216, height: 832, steps: 30, cfg: 5.5,
  sampler: 'dpmpp_2m', scheduler: 'karras', seed: null, variants: 1, priority: 0,
}

function editPrevious(suggested: Generation, title: string): Generation {
  return {
    ...initial, title, project_id: suggested.project_id, workflow_id: suggested.workflow_id,
    workflow_version: suggested.workflow_version, checkpoint: suggested.checkpoint, positive: suggested.positive,
    negative: suggested.negative, brief: suggested.brief, width: suggested.width, height: suggested.height,
    steps: suggested.steps, cfg: suggested.cfg, sampler: suggested.sampler, scheduler: suggested.scheduler,
    seed: suggested.seed, priority: suggested.priority, denoise: suggested.denoise,
    reference_revision_id: suggested.reference_revision_id, reference_weight: suggested.reference_weight,
  }
}

export function Create({ settings, projects, latest, job, source, onOpen, onQueued }: {
  settings: Settings; projects: Project[]; latest?: Asset; job?: Job; source?: Asset
  onOpen: (asset: Asset) => void; onQueued: (jobs: Job[]) => void
}) {
  const suggested = source?.revisions[0]?.provenance.parameters
  const [form, setForm] = useState<Generation>(() => suggested && source
    ? editPrevious(suggested, source.title)
    : { ...initial, ...settings.workflows.find(item => item.id === initial.workflow_id && item.version === 1)?.defaults })
  const [seedList, setSeedList] = useState('')
  const [error, setError] = useState('')
  const [referenceError, setReferenceError] = useState('')
  const [busy, setBusy] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [uploadedAsset, setUploadedAsset] = useState<Asset>()
  const [plan, setPlan] = useState<{ request: Generation; estimate: Estimate }>()
  const [briefMode, setBriefMode] = useState(false)
  const [referenceSearch, setReferenceSearch] = useState('')
  const selectedModel = form.checkpoint || settings.models[0] || ''
  const [workflowId, workflowVersion] = [form.workflow_id, form.workflow_version]
  const workflow = [...settings.workflows, ...settings.historical_workflows].find(
    item => item.id === workflowId && item.version === workflowVersion)
  const historicWorkflow = settings.historical_workflows.find(item =>
    item.id === suggested?.workflow_id && item.version === suggested?.workflow_version)
  const workflowOptions = historicWorkflow ? [...settings.workflows, historicWorkflow] : settings.workflows
  const revisionTarget = source && suggested?.workflow_id === workflowId && suggested.workflow_version === workflowVersion
    ? source : undefined
  const references = useData<Asset[]>(workflow?.requires_reference ? `/studio/assets?limit=60&q=${encodeURIComponent(referenceSearch)}` : null)
  const listedAssets = references.value ?? []
  const withUploaded = uploadedAsset && !listedAssets.some(asset => asset.id === uploadedAsset.id)
    ? [uploadedAsset, ...listedAssets] : listedAssets
  const referenceOptions = withUploaded.flatMap(asset => asset.revisions
    .filter(revision => Boolean(master(revision))).map(revision => ({ asset, revision })))
  const selectedReference = referenceOptions.find(({ revision }) => revision.id === form.reference_revision_id)
  const variant = latest?.revisions[0]
  const original = master(variant)

  function edit<Key extends keyof Generation>(key: Key, value: Generation[Key]) {
    setPlan(undefined)
    setForm(current => ({ ...current, [key]: value }))
  }

  function selectWorkflow(value: string) {
    const next = workflowOptions.find(item => `${item.id}:${item.version}` === value)
    if (!next) return
    setPlan(undefined)
    setError('')
    setReferenceError('')
    setBriefMode(false)
    setSeedList('')
    setReferenceSearch('')
    setForm(current => ({
      ...initial, ...next.defaults, title: current.title, project_id: current.project_id,
      workflow_id: next.id, workflow_version: next.version,
    }))
  }

  async function uploadReference(file: File) {
    setUploading(true)
    setReferenceError('')
    try {
      const upload = new FormData()
      upload.set('image', file)
      upload.set('title', file.name.replace(/\.[^.]+$/, '').trim().slice(0, 160) || 'Imagen de referencia')
      upload.set('project_id', form.project_id)
      upload.set('category', 'composition_assets')
      upload.set('source', 'user_supplied')
      upload.set('origin', 'Referencia aportada desde el editor')
      const asset = await api<Asset>('/studio/assets/import', { method: 'POST', body: upload })
      setUploadedAsset(asset)
      edit('reference_revision_id', asset.revisions[0].id)
      references.refresh()
    } catch (reason) {
      setReferenceError((reason as Error).message)
    } finally {
      setUploading(false)
    }
  }

  async function enqueue(request: Generation) {
    const url = revisionTarget ? `/assets/${revisionTarget.id}/regenerate` : '/jobs'
    onQueued(await write<Job[]>(url, 'POST', request))
    setPlan(undefined)
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    setBusy(true)
    try {
      if (plan) {
        await enqueue({ ...plan.request, confirm_batch: true })
      } else {
        const data = { ...form, checkpoint: selectedModel }
        if (seedList.trim()) {
          data.seeds = seedList.split(',').map(value => Number(value.trim()))
          data.variants = 1
          data.seed = null
        }
        if ((data.seeds?.length ?? data.variants) > 1) {
          const estimate = await write<Estimate>('/jobs/estimate', 'POST', data)
          setPlan({ request: data, estimate })
        } else {
          await enqueue(data)
        }
      }
    } catch (reason) {
      setError((reason as Error).message)
    } finally { setBusy(false) }
  }

  return <div className="create-layout">
    <form className="panel editor" onSubmit={submit}>
      <div className="panel-header"><div className="icon-box"><Sparkles size={19} /></div>
        <div><h2>{revisionTarget ? 'Regenerar una revisión' : 'Editor de generación'}</h2>
          <p>{revisionTarget ? revisionTarget.title : 'Define la escena y los parámetros del trabajo.'}</p></div></div>
      <div className="editor-body">
        <Field name="Workflow"><select className="workflow-select" value={`${workflowId}:${workflowVersion}`}
          disabled={uploading || busy} onChange={e => selectWorkflow(e.target.value)}>
          {workflowOptions.map(item => <option key={`${item.id}:${item.version}`}
            value={`${item.id}:${item.version}`}>{item.title}</option>)}</select></Field>
        {workflow?.requires_reference && <section className="reference-block" aria-label="Condicionamiento visual">
          <h3>Imagen de referencia</h3>
          <label className="reference-dropzone" onDragOver={e => e.preventDefault()} onDrop={e => {
            e.preventDefault()
            const file = e.dataTransfer.files[0]
            if (file && !uploading && !busy) void uploadReference(file)
          }}>
            <input type="file" aria-label="Subir imagen de referencia" accept="image/png,image/jpeg,image/webp"
              disabled={uploading || busy} onChange={e => {
              const file = e.currentTarget.files?.[0]
              e.currentTarget.value = ''
              if (file) void uploadReference(file)
            }} />
            <Upload size={20} aria-hidden />
            <span><strong>{selectedReference ? 'Cambiar imagen de referencia' : 'Subir imagen de referencia'}</strong>
              <small>Arrastra un archivo o haz clic para elegirlo. PNG, JPEG o WebP.</small></span>
          </label>
          {uploading && <p className="muted" role="status">Importando la imagen…</p>}
          {selectedReference && <div className="reference-selection">
            <Artwork revision={selectedReference.revision} title={selectedReference.asset.title} />
            <span>{selectedReference.asset.title} <small className="muted">· v{selectedReference.revision.number}</small></span>
          </div>}
          {form.reference_revision_id && !selectedReference && <p className="muted" role="status">Referencia seleccionada.</p>}
          <details className="reference-library"><summary>Elegir de la biblioteca</summary>
            <div className="detail-fields">
              <Field name="Buscar en la biblioteca"><input value={referenceSearch} maxLength={180}
                placeholder="Escribe el título de una obra" onChange={e => setReferenceSearch(e.target.value)} /></Field>
              <Field name="Revisión de referencia"><select value={form.reference_revision_id ?? ''} disabled={uploading}
                onChange={e => edit('reference_revision_id', e.target.value || null)}>
                <option value="">Seleccionar una obra</option>
                {form.reference_revision_id && !selectedReference && <option value={form.reference_revision_id}>Revisión guardada</option>}
                {referenceOptions.map(({ asset, revision }) => <option key={revision.id} value={revision.id}>{asset.title} · v{revision.number}</option>)}
              </select></Field>
            </div>
          </details>
          <div className="form-grid">
            <Field name="Peso de referencia"><input type="number" required min={0.01} max={2} step={0.01}
              value={form.reference_weight ?? ''} onChange={e => edit('reference_weight', e.target.value ? +e.target.value : null)} /></Field>
            <Field name="Denoise"><input type="number" required min={0.01} max={1} step={0.01}
              value={form.denoise ?? ''} onChange={e => edit('denoise', e.target.value ? +e.target.value : null)} /></Field>
          </div>
          <Feedback error={referenceError || references.error} />
        </section>}
        <Field name="Título del trabajo"><input required maxLength={160} placeholder="Ej. Observatorio de las mareas"
          value={form.title} onChange={e => edit('title', e.target.value)} /></Field>
        <div className="form-grid">
          <Field name="Proyecto"><select value={form.project_id} disabled={!!revisionTarget}
            onChange={e => edit('project_id', e.target.value)}>
            {(projects.length ? projects : [{ id: 'studio', title: 'Studio' }]).map(project =>
              <option key={project.id} value={project.id}>{project.title}</option>)}</select></Field>
          <Field name="Checkpoint de ComfyUI"><select required value={selectedModel}
            onChange={e => edit('checkpoint', e.target.value)}>
            {!selectedModel && <option value="">Sin modelos disponibles</option>}
            {selectedModel && !settings.models.includes(selectedModel) && <option value={selectedModel}>{selectedModel} · no disponible</option>}
            {settings.models.map(model => <option key={model}>{model}</option>)}</select></Field>
        </div>
        {!!settings?.profiles.length && <Field name="Aplicar perfil de modelo"><select value="" onChange={e => {
          if (!e.target.value) return
          const profile = settings.profiles[Number(e.target.value)]
          const [width, height] = profile.resolutions[0] ?? [form.width, form.height]
          const checkpoint = profile.checkpoint && settings.models.includes(profile.checkpoint)
            ? profile.checkpoint : form.checkpoint
          setPlan(undefined)
          setForm({ ...form, checkpoint, width, height, sampler: profile.sampler,
            scheduler: profile.scheduler, steps: profile.steps, cfg: profile.cfg })
        }}><option value="">Seleccionar parámetros predefinidos</option>
          {settings.profiles.map((profile, index) => <option key={`${profile.family}-${index}`} value={index}>
            {profile.family}{profile.checkpoint ? ` · ${profile.checkpoint}` : ''}</option>)}</select></Field>}
        <div className="segments" aria-label="Modo de prompt">
          <button type="button" aria-pressed={!briefMode} onClick={() => setBriefMode(false)}>Prompt manual</button>
          <button type="button" aria-pressed={briefMode} onClick={() => setBriefMode(true)}>Brief artístico</button>
        </div>
        {briefMode ? <div className="form-grid brief-grid">{fields.map(([key, label]) =>
          <Field key={key} name={label}><input maxLength={500} value={form.brief?.[key] ?? ''}
            onChange={e => { setForm(current => ({ ...current, positive: '', brief: { ...current.brief, [key]: e.target.value } })); setPlan(undefined) }} /></Field>)}
        </div> : <Field name="Prompt positivo"><textarea rows={5} maxLength={7000} value={form.positive}
          placeholder="Describe la arquitectura, la atmósfera, la luz y el espacio para el primer plano…"
          onChange={e => edit('positive', e.target.value)} /></Field>}
        <Field name="Prompt negativo"><textarea rows={2} maxLength={7000} value={form.negative}
          placeholder="Elementos que quieres excluir" onChange={e => edit('negative', e.target.value)} /></Field>
        <div className="form-grid parameters">
          <Field name="Ancho"><input type="number" min={256} max={1536} step={64} required value={form.width || ''}
            onChange={e => edit('width', +e.target.value)} /></Field>
          <Field name="Alto"><input type="number" min={256} max={1536} step={64} required value={form.height || ''}
            onChange={e => edit('height', +e.target.value)} /></Field>
          <Field name="Pasos"><input type="number" min={1} max={60} required value={form.steps || ''}
            onChange={e => edit('steps', +e.target.value)} /></Field>
          <Field name="CFG"><input type="number" min={1} max={15} step={0.1} required value={form.cfg || ''}
            onChange={e => edit('cfg', +e.target.value)} /></Field>
        </div>
        <details><summary>Semilla, sampler y lote <ChevronDown size={15} /></summary>
          <div className="form-grid detail-fields">
            <Field name="Semilla"><div className="joined"><input aria-label="Semilla" type="number" min={0} max={Number.MAX_SAFE_INTEGER}
              placeholder="Aleatoria" value={form.seed ?? ''} onChange={e => edit('seed', e.target.value ? +e.target.value : null)} />
              <button type="button" className="icon-button" title="Elegir semilla aleatoria" onClick={() =>
                edit('seed', crypto.getRandomValues(new Uint32Array(1))[0])}><Dice5 size={18} /></button></div></Field>
            <Field name="Variantes"><input type="number" min={1} max={32} value={form.variants || ''}
              onChange={e => edit('variants', +e.target.value)} /></Field>
            <Field name="Sampler"><select value={form.sampler} onChange={e => edit('sampler', e.target.value)}>
              {(settings?.samplers.length ? settings.samplers : [form.sampler]).map(item => <option key={item}>{item}</option>)}</select></Field>
            <Field name="Scheduler"><select value={form.scheduler} onChange={e => edit('scheduler', e.target.value)}>
              {(settings?.schedulers.length ? settings.schedulers : [form.scheduler]).map(item => <option key={item}>{item}</option>)}</select></Field>
            <Field name="Semillas explícitas separadas por comas" wide><input value={seedList} onChange={e =>
              { setSeedList(e.target.value); setPlan(undefined) }} placeholder="Opcional" /></Field>
            <Field name="Prioridad"><input type="number" min={-10} max={10} value={form.priority}
              onChange={e => edit('priority', +e.target.value)} /></Field>
          </div>
        </details>
        {plan && <div className="batch-plan" role="status">
          <strong>{plan.estimate.images} imágenes · límite de {plan.estimate.max_batch} por lote</strong>
          <span>{size(plan.estimate.estimated_master_bytes)} estimados para los maestros RGB.
            {plan.estimate.duration_seconds === null ? ' Aún no hay mediciones comparables.'
              : ` ${plan.estimate.duration_seconds} s estimados a partir de ${plan.estimate.duration_samples} trabajos.`}</span>
        </div>}
        <Feedback error={error} />
        <button className="primary generate" disabled={busy || uploading || !settings.models.includes(selectedModel)
          || (workflow?.requires_reference && !form.reference_revision_id)}>
          <Sparkles size={17} /> {busy ? 'Procesando…' : plan ? 'Confirmar y generar'
            : form.variants > 1 || seedList ? 'Estimar el lote' : 'Generar imagen'}</button>
      </div>
    </form>
    <section className="panel result-panel">
      <div className="panel-header"><div className="icon-box"><Images size={19} /></div>
        <div><h2>Vista de resultados</h2><p>{latest ? 'Última obra registrada' : 'Previsualización del trabajo'}</p></div>
        {job && <Status state={job.state} />}</div>
      <div className="result-image"><Artwork revision={variant} title={latest?.title ?? 'Generación'} /></div>
      {latest && <div className="result-caption"><div>
        <div className="small muted">{categories[latest.category]}</div><h3>{latest.title}</h3>
        {original && <p className="muted">{original.width} × {original.height} · {original.mime.split('/')[1].toUpperCase()} maestro</p>}
      </div><button className="secondary" onClick={() => onOpen(latest)}>Ver obra <ArrowUpRight size={16} /></button></div>}
    </section>
  </div>
}

