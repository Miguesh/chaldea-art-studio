import { expect, test } from '@playwright/test'
import { randomUUID } from 'node:crypto'

const sample = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=',
  'base64',
)

test('importar, revisar y resolver una imagen de prueba', async ({ page, request }) => {
  const stableId = randomUUID().slice(0, 8)
  const title = `Fixture sintética ${stableId}`
  const consumerId = `e2e-${stableId}`
  const entityId = `synthetic-fixture-${stableId}`
  await page.goto('/#library')
  await expect(page.getByRole('heading', { name: 'Biblioteca de arte' })).toBeVisible()
  await page.getByRole('button', { name: 'Importar imagen' }).click()
  await page.getByLabel('Título', { exact: true }).fill(title)
  await page.getByLabel('Archivo PNG, JPEG o WebP').setInputFiles({
    name: 'fixture-sintetica.png', mimeType: 'image/png', buffer: sample,
  })
  await page.getByLabel('Origen y procedencia').fill('Fixture sintética de Playwright')
  await page.getByRole('button', { name: 'Guardar imagen' }).click()
  const dialog = page.getByRole('dialog', { name: 'Detalle de obra' })
  await expect(dialog.getByRole('heading', { name: title })).toBeVisible()
  await dialog.getByRole('button', { name: 'Aprobar', exact: true }).click()
  await expect(dialog.getByText('Aprobado', { exact: true })).toBeVisible()
  const revision = await dialog.getByLabel('Revisión', { exact: true }).inputValue()
  await dialog.getByRole('button', { name: 'Cerrar detalle' }).click()
  await page.getByRole('link', { name: 'Asignaciones', exact: true }).click()
  await page.getByLabel('ID de proyecto').fill(consumerId)
  await page.getByLabel('Nombre del proyecto').fill(consumerId)
  await page.getByRole('button', { name: 'Crear proyecto' }).click()
  await page.getByLabel('Proyecto consumidor').selectOption(consumerId)
  await page.getByLabel('Revisión aprobada').selectOption(revision)
  await page.getByLabel('Tipo de entidad').fill('environment')
  await page.getByLabel('Identificador de entidad').fill(entityId)
  await page.getByLabel('Propósito').fill('hero-background')
  await page.getByRole('button', { name: 'Guardar asignación' }).click()
  await expect(page.locator('.assignment-list').getByText(entityId, { exact: true })).toBeVisible()
  const resolve = await request.get(`/api/v1/consumers/${consumerId}/assets?entity_type=environment&entity_id=${entityId}`)
  expect(resolve.ok()).toBeTruthy()
  const data = await resolve.json()
  expect(data.assets).toHaveLength(1)
  expect(data.assets[0].official).toBe(false)
  expect((await request.get(data.assets[0].media[0].url)).headers()['content-type']).toBe('image/webp')
  const manifest = await request.get(`/api/v1/consumers/${consumerId}/manifest`)
  expect((await manifest.json()).assets).toEqual([])
})

test('navegar en móvil y consultar el estado real de la instancia de prueba', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Crear obra' })).toBeVisible()
  await page.getByRole('button', { name: 'Abrir navegación' }).click()
  await page.getByRole('link', { name: 'Configuración', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Configuración', exact: true })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Almacenamiento' })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})

test('V2 muestra el área de carga arriba y restaura los parámetros de su propio archivo', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const name = `referencia-fixture-${randomUUID().slice(0, 8)}`
  await page.goto('/#create')
  const workflow = page.getByLabel('Workflow', { exact: true })
  await expect(workflow.locator('option')).toHaveText([
    'Illustrious V1 · Solo prompt',
    'Illustrious V2 · Prompt + imagen de referencia',
  ])
  await expect(page.getByLabel('Subir imagen de referencia')).toHaveCount(0)
  const positive = await page.getByLabel('Prompt positivo').inputValue()
  const negative = await page.getByLabel('Prompt negativo').inputValue()
  expect(negative).toContain('jpeg artifacts, nsfw')
  await workflow.selectOption('environment:2')
  const dropzone = page.locator('.reference-dropzone')
  await expect(dropzone).toBeInViewport({ ratio: 1 })
  await expect(page.getByLabel('Prompt positivo')).toHaveValue(positive)
  await expect(page.getByLabel('Prompt negativo')).toHaveValue(/lowres.*bad proportions.*oversaturated colors/)
  await expect(page.getByLabel('Peso de referencia')).toHaveValue('0.15')
  await page.getByText('Semilla, sampler y lote', { exact: true }).click()
  await expect(page.getByLabel('Semilla', { exact: true })).toHaveValue('264195316277681')
  const imported = page.waitForResponse(response =>
    response.url().endsWith('/api/v1/studio/assets/import') && response.request().method() === 'POST')
  await page.getByLabel('Subir imagen de referencia').setInputFiles({
    name: `${name}.png`, mimeType: 'image/png', buffer: sample,
  })
  const response = await imported
  expect(response.status(), await response.text()).toBe(201)
  const asset = await response.json()
  await expect(page.getByRole('img', { name, exact: true }).first()).toBeVisible()
  await page.getByText('Elegir de la biblioteca', { exact: true }).click()
  await expect(page.getByLabel('Revisión de referencia')).toHaveValue(asset.revisions[0].id)
  await workflow.selectOption('environment:1')
  await expect(page.getByLabel('Subir imagen de referencia')).toHaveCount(0)
  await expect(page.getByLabel('Prompt negativo')).toHaveValue(negative)
  await expect(page.getByLabel('Semilla', { exact: true })).toHaveValue('749238707659047')
})

