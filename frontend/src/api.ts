export const categories = {
  official_assets: 'Arte oficial',
  generated_environments: 'Entornos generados',
  composition_assets: 'Capas de composición',
  servant_variations: 'Variaciones de personajes',
} as const

export type Category = keyof typeof categories
export type Section = 'create' | 'library' | 'queue' | 'review' | 'assignments' | 'settings' | 'craft-essences'
export type ReviewState = 'pending' | 'approved' | 'rejected' | 'archived'

export const labels: Record<string, string> = {
  pending: 'Por revisar', approved: 'Aprobado', rejected: 'Rechazado', archived: 'Archivado',
  queued: 'En cola', submitted: 'Enviado', running: 'Generando', succeeded: 'Completado',
  failed: 'Fallido', cancelled: 'Cancelado', interrupted: 'Interrumpido', unknown: 'Sin confirmar',
  official: 'Oficial', generated: 'Generado', user_supplied: 'Aportado por el usuario',
  private: 'Privado', published: 'Publicado', verified_distribution: 'Distribución verificada',
}

export interface Media {
  id: string
  role: string
  url: string
  width: number
  height: number
  mime: string
  alpha: boolean
  sha256: string
  bytes: number
  local: boolean
  remote_verified: boolean
  sync_error: string | null
}

export interface Revision {
  id: string
  number: number
  sha256: string
  job_id: string | null
  review: ReviewState
  rights: string
  rights_evidence?: string | null
  publication: string
  provenance: Record<string, unknown> & { parameters?: Generation }
  media: Media[]
}

export interface Asset {
  id: string
  title: string
  category: Category
  description: string
  tags: string[]
  source_type: string
  source_entity_id: string | null
  region: string | null
  collection_id: string | null
  project_id: string
  favorite: boolean
  preferred_revision: number
  revisions: Revision[]
}

export interface Generation {
  title: string
  project_id: string
  workflow_id: string
  workflow_version: number
  checkpoint: string
  positive: string
  negative: string
  brief?: Record<string, string>
  width: number
  height: number
  steps: number
  cfg: number
  sampler: string
  scheduler: string
  denoise?: number | null
  reference_revision_id?: string | null
  reference_weight?: number | null
  seed: number | null
  seeds?: number[]
  variants: number
  priority: number
  confirm_batch?: boolean
}

export interface Job {
  id: string
  batch_id: string
  state: string
  error: string | null
  current_step: number | null
  total_steps: number | null
  seconds: number | null
  external_id: string | null
  request: Generation & { craft_essence?: { entry_id: string } }
  asset_id: string | null
  created_at: string
}

export interface Settings {
  comfyui: { status: 'online' | 'offline'; url: string; version?: string; error?: string;
    discovery_error?: string; devices?: { name: string; vram_total: number }[] }
  models: string[]
  samplers: string[]
  schedulers: string[]
  workflows: Workflow[]
  historical_workflows: Workflow[]
  storage: { mode: string; master_and_derivative_bytes: number; cache_bytes: number;
    cache_budget_bytes: number; private_remote_configured: boolean; publishing_configured: boolean }
  security: { loopback_only: boolean; trusted_workflows_only: boolean; worker_concurrency: number }
  profiles: ModelProfile[]
}

export interface Workflow {
  id: string
  version: number
  title: string
  category: Category
  family: string
  graph: string
  requires_reference: boolean
  defaults: Partial<Generation>
}

export interface ModelProfile {
  family: string
  checkpoint: string | null
  resolutions: [number, number][]
  sampler: string
  scheduler: string
  steps: number
  cfg: number
}

export interface Project { id: string; title: string }
export interface Collection { id: string; name: string; category: Category; project_id: string }
export interface Assignment {
  id: string
  consumer_id: string
  entity_type: string
  entity_id: string
  region: string
  purpose: string
  edition: string
  revision_id: string
  priority: number
  active: boolean
}
export interface Estimate {
  images: number
  confirmation_required: boolean
  max_batch: number
  duration_seconds: number | null
  duration_samples: number
  estimated_master_bytes: number
}

export async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`/api/v1${path}`, options)
  if (!response.ok) {
    const data = await response.json().catch(() => ({}))
    const detail = data.detail
    const message = Array.isArray(detail) ? detail.map((item: { loc?: string[]; msg: string }) =>
      `${item.loc?.slice(1).join('.') || 'Solicitud'} · ${item.msg}`).join(' / ') : detail
    throw new Error(message || `Error HTTP ${response.status}`)
  }
  return response.json()
}

export function write<T>(path: string, method: 'POST' | 'PATCH', body?: unknown) {
  return api<T>(`/studio${path}`, {
    method,
    ...(body === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  })
}

export const master = (revision?: Revision) => revision?.media.find(item => item.role === 'master')
export const preview = (revision?: Revision) => revision?.media.find(item => item.role === 'web-1080')
  ?? revision?.media.find(item => item.role !== 'master' && item.width > 320) ?? master(revision)
export const thumbnail = (revision?: Revision) => revision?.media.find(item => item.role === 'web-320')
  ?? preview(revision)
export function size(bytes: number) {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(2)} MB`
  return `${Math.round(bytes / 1024)} KB`
}

