import { expect, test } from '@playwright/test'

test('desplazarse y revisar fondos sin marcar el que está al lado', async ({ page }) => {
  const names = ['Cañón', 'Galería', 'Bosque']
  const entries = names.map((name, index) => ({
    id: `card-${index}`, stage: 'review', slot: index + 1, error: null, updated_at: '2026-12-11T12:00:00Z',
    catalog: { name, catalog_id: index + 100, region: 'NA', category: 'event', catalog_revision: 'test' },
  }))
  const decisions: unknown[] = []
  await page.route('**/review-test-image.png', route => route.fulfill({
    contentType: 'image/png',
    body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+x2i0AAAAASUVORK5CYII=', 'base64'),
  }))
  await page.route('**/api/v1/studio/craft-essences{,/**}', async route => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/craft-essences')) return route.fulfill({ json: {
      phase: 'review', copies: 3, identities: 3, remaining: 0, inventory: { eligible: 3 }, pilot: {}, error: null,
    } })
    if (path.endsWith('/entries')) return route.fulfill({ json: entries })
    const item = entries.find(row => path.includes(`/entries/${row.id}`))
    if (!item) return route.fulfill({ status: 404, json: {} })
    if (path.endsWith('/action')) {
      const payload = route.request().postDataJSON()
      decisions.push({ id: item.id, ...payload })
      item.stage = payload.action === 'approve' ? 'approved' : 'rejected'
      item.updated_at = '2026-12-11T12:01:00Z'
    }
    return route.fulfill({ json: {
      ...item, original_url: '/review-test-image.png', attempts: [{
        id: `attempt-${item.id}`, media: [{ role: 'web-1536', url: '/review-test-image.png' }], storage: { verified: true },
      }],
    } })
  })

  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/#craft-essences')
  const controls = page.getByRole('region', { name: 'Revisión rápida' })
  const current = page.locator('.ce-preview h2')
  await expect(current).toHaveText('Cañón')
  await expect(controls.getByRole('button', { name: 'Anterior' })).toBeDisabled()
  await expect(page.getByRole('img', { name: 'Fondo de Cañón' })).toBeVisible()
  await controls.getByRole('button', { name: 'Siguiente' }).click()
  await expect(current).toHaveText('Galería')
  await page.keyboard.press('ArrowLeft')
  await expect(current).toHaveText('Cañón')
  await page.locator('.ce-preview').evaluate(node => {
    const send = (name: string, clientX: number) => node.dispatchEvent(new TouchEvent(name, {
      bubbles: true, changedTouches: [new Touch({ identifier: 1, target: node, clientX, clientY: 220 })],
    }))
    send('touchstart', 305)
    send('touchend', 105)
  })
  await expect(current).toHaveText('Galería')
  expect(decisions).toEqual([])
  await controls.getByRole('button', { name: 'Aprobar y asignar' }).click()
  await expect(current).toHaveText('Bosque')
  await controls.getByRole('button', { name: 'Rechazar' }).click()
  await controls.getByRole('textbox', { name: 'Otro motivo' }).fill('Otro')
  await page.keyboard.press('ArrowLeft')
  await expect(current).toHaveText('Bosque')
  await controls.getByRole('button', { name: 'Figuras humanas' }).click()
  await expect(current).toHaveText('Cañón')
  await controls.getByRole('button', { name: 'Aprobar y asignar' }).click()
  await expect(controls.getByText('Sin pendientes')).toBeVisible()
  expect(decisions).toEqual([
    { id: 'card-1', action: 'approve', attempt_id: 'attempt-card-1', note: null },
    { id: 'card-2', action: 'reject', attempt_id: 'attempt-card-2', note: 'Figuras humanas' },
    { id: 'card-0', action: 'approve', attempt_id: 'attempt-card-0', note: null },
  ])
  await controls.getByRole('button', { name: 'Todos', exact: true }).click()
  await expect(current).toHaveText('Cañón')
  await expect(controls.getByRole('button', { name: 'Aprobar y asignar' })).toHaveCount(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})
