import { Aperture, ArrowRight, Brush, CircleCheck, FolderOpen, Images, Layers, Link2, ListOrdered,
  Menu, Mountain, Settings2, Sparkles } from 'lucide-react'
import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { api, categories, type Asset, type Category, type Collection, type Job, type Project,
  type Revision, type Section, type Settings } from './api'
import { Feedback, useData } from './components'
import { Create } from './Create'
import { Inspector, Library } from './Library'
import { Assignments, Configuration, Queue } from './Operations'
import { CraftEssences } from './CraftEssences'
import './style.css'

const sections = {
  create: { label: 'Crear', title: 'Crear obra', subtitle: 'Prepara una escena y genera arte con tu instalación local.', icon: Sparkles },
  library: { label: 'Biblioteca', title: 'Biblioteca de arte', subtitle: 'Explora y organiza el archivo visual del estudio.', icon: Images },
  queue: { label: 'Producción', title: 'Cola de producción', subtitle: 'Supervisa trabajos, diagnósticos y variantes.', icon: ListOrdered },
  'craft-essences': { label: 'Campaña CE', title: 'Campaña de Craft Essences', subtitle: 'Piloto NA de análisis visual y entornos Illustrious V1.', icon: Layers },
  review: { label: 'Revisión', title: 'Revisión de arte', subtitle: 'Compara revisiones y decide qué obras pasan a la colección.', icon: CircleCheck },
  assignments: { label: 'Asignaciones', title: 'Asignaciones', subtitle: 'Vincula revisiones aprobadas con proyectos y entidades externas.', icon: Link2 },
  settings: { label: 'Configuración', title: 'Configuración', subtitle: 'Consulta la conexión, los modelos y el almacenamiento del estudio.', icon: Settings2 },
}
const libraryIcons = { official_assets: FolderOpen, generated_environments: Mountain,
  composition_assets: Layers, servant_variations: Brush }

function locationState(): { section: Section; category: Category | '' } {
  const [section, category] = window.location.hash.slice(1).split('/')
  return { section: Object.hasOwn(sections, section) ? section as Section : 'create',
    category: Object.hasOwn(categories, category) ? category as Category : '' }
}

function App() {
  const [navigation, setNavigation] = useState(locationState)
  const [drawer, setDrawer] = useState(false)
  const [refreshKey, setRefreshKey] = useState(0)
  const [opened, setOpened] = useState<{ asset: Asset; revision?: Revision }>()
  const [regenerate, setRegenerate] = useState<Asset>()
  const settings = useData<Settings>('/studio/settings', 20000)
  const projects = useData<Project[]>('/studio/projects')
  const collections = useData<Collection[]>('/studio/collections')
  const jobs = useData<Job[]>('/studio/jobs', 1800)
  const latest = useData<Asset[]>('/studio/assets?limit=1', 5500)
  const { section, category } = navigation
  const activeJobs = jobs.value?.filter(job => ['queued', 'submitted', 'running'].includes(job.state)).length
  const connection = settings.value?.comfyui.status
  const title = section === 'library' && category ? categories[category] : sections[section].title

  useEffect(() => {
    const move = () => { setNavigation(locationState()); setDrawer(false) }
    const escape = (event: KeyboardEvent) => { if (event.key === 'Escape') { setOpened(undefined); setDrawer(false) } }
    window.addEventListener('hashchange', move)
    window.addEventListener('keydown', escape)
    return () => { window.removeEventListener('hashchange', move); window.removeEventListener('keydown', escape) }
  }, [])

  function go(next: Section) {
    setNavigation({ section: next, category: '' })
    window.location.hash = next
  }
  function syncLibrary() { setRefreshKey(n => n + 1); latest.refresh() }
  function open(asset: Asset, revision?: Revision) { setOpened({ asset, revision }) }

  return <div className="shell"><a className="skip" href="#main">Ir al contenido</a>
    {drawer && <button className="nav-scrim" aria-label="Cerrar navegación" onClick={() => setDrawer(false)} />}
    <aside className={`sidebar ${drawer ? 'visible' : ''}`}>
      <a className="brand" aria-label="CHALDE.AI Art Studio, inicio" href="#create" onClick={() => setRegenerate(undefined)}>
        <span className="brand-icon"><Aperture size={22} strokeWidth={2.2} /></span>
        <span><strong>CHALDE.AI</strong><small>ART STUDIO</small></span>
      </a>
      <div className="sidebar-content">
        <div className="nav-label">Espacio de trabajo</div>
        <nav aria-label="Espacio de trabajo">{Object.entries(sections).map(([id, item]) => {
          const Icon = item.icon
          return <a key={id} className={section === id && !category ? 'selected' : ''}
            aria-current={section === id && !category ? 'page' : undefined} href={`#${id}`}
            onClick={() => { if (id === 'create') setRegenerate(undefined); setDrawer(false) }}>
            <Icon size={19} /><span>{item.label}</span>{id === 'queue' && !!activeJobs && <em>{activeJobs}</em>}</a>
        })}</nav>
        <div className="nav-label libraries-label">Bibliotecas</div>
        <nav aria-label="Bibliotecas">{Object.entries(categories).map(([id, label]) => {
          const Icon = libraryIcons[id as Category]
          return <a key={id} className={section === 'library' && category === id ? 'selected' : ''}
            aria-current={section === 'library' && category === id ? 'page' : undefined}
            href={`#library/${id}`} onClick={() => setDrawer(false)}><Icon size={17} /><span>{label}</span></a>
        })}</nav>
      </div>
      <div className="sidebar-footer"><div className="studio-dot"><span /></div><div>Estudio local<small>v0.2.0</small></div></div>
    </aside>
    <main id="main">
      <header className="topbar">
        <button className="icon-button mobile-menu" aria-label="Abrir navegación" onClick={() => setDrawer(!drawer)}><Menu size={23} /></button>
        <div className="breadcrumb"><span>Estudio</span><span className="slash">/</span>{sections[section].label}</div>
        <a href="#settings" className={`connection ${connection ?? 'checking'}`} aria-label="Estado de ComfyUI"><i />
          {connection === 'online' ? 'ComfyUI conectado' : connection === 'offline' ? 'ComfyUI sin conexión'
            : settings.error ? 'Diagnóstico no disponible' : 'Consultando ComfyUI'}</a>
      </header>
      <div className="workspace">
        <div className="section-heading"><div><h1>{title}</h1><p>{sections[section].subtitle}</p></div>
          {section === 'create' && <a className="secondary heading-action" href="#library">Abrir biblioteca <ArrowRight size={17} /></a>}</div>
        {section === 'create' && !settings.value && <Feedback loading={!settings.error} error={settings.error} />}
        {section === 'create' && settings.value && <Create key={regenerate?.id ?? 'new'} settings={settings.value} projects={projects.value ?? []}
          latest={latest.value?.[0]} job={jobs.value?.[0]} source={regenerate} onOpen={open}
          onQueued={() => { jobs.refresh(); go('queue') }} />}
        {(section === 'library' || section === 'review') && <Library key={`${section}/${category}`} selectedCategory={category}
          projects={projects.value ?? []} collections={collections.value ?? []} refreshKey={refreshKey}
          reviewMode={section === 'review'} onOpen={open} onChange={syncLibrary} />}
        {section === 'queue' && <Queue jobs={jobs.value} error={jobs.error} refresh={jobs.refresh}
          openAsset={async id => open(await api<Asset>(`/studio/assets/${id}`))} />}
        {section === 'craft-essences' && <CraftEssences />}
        {section === 'assignments' && <Assignments projects={projects.value ?? []} collections={collections.value ?? []}
          onChange={() => { projects.refresh(); collections.refresh() }} />}
        {section === 'settings' && <Configuration settings={settings.value} error={settings.error} refresh={settings.refresh} />}
      </div>
    </main>
    {opened && <Inspector key={`${opened.asset.id}/${opened.revision?.id ?? ''}`} asset={opened.asset} revisionId={opened.revision?.id}
      projects={projects.value ?? []} collections={collections.value ?? []} settings={settings.value}
      onClose={() => setOpened(undefined)} onChange={syncLibrary}
      onRegenerate={asset => { setRegenerate(asset); setOpened(undefined); go('create') }} />}
  </div>
}

createRoot(document.getElementById('root')!).render(<App />)

