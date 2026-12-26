import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { expect, test, type Page } from '@playwright/test'

const REPO_ROOT = path.resolve(process.cwd(), '..', '..')
const PYTHON_EXE = path.join(REPO_ROOT, 'apps', 'api', '.venv', 'Scripts', 'python.exe')
const E2E_RUN_STARTED_AT = new Date(Date.now() - 5000).toISOString()

function attachErrorGuards(page: Page) {
  const pageErrors: string[] = []
  const consoleErrors: string[] = []
  page.on('pageerror', (err) => pageErrors.push(err.message))
  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      consoleErrors.push(msg.text())
    }
  })
  return () => {
    expect(pageErrors, `Uncaught pageerror(s): ${pageErrors.join(' | ')}`).toEqual([])
    expect(consoleErrors, `Console error(s): ${consoleErrors.join(' | ')}`).toEqual([])
  }
}

async function signInAs(page: Page, username: string, password: string) {
  await page.getByRole('button', { name: 'Sign In', exact: true }).first().click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toBeVisible()
  await dialog.getByPlaceholder('e.g. planner').fill(username)
  await dialog.getByPlaceholder('Password').fill(password)
  await dialog.getByRole('button', { name: 'Sign In' }).click()
  await expect(dialog).toBeHidden({ timeout: 10_000 })
  await expect(page.locator('.user-pill', { hasText: username })).toBeVisible({ timeout: 10_000 })
}

test.describe.serial('Fuel Network Planner — Full 5-Route E2E', () => {
  test.afterAll(() => {
    // Guard #3: clean up E2E-created scenarios, zoning reviews, and dispatch runs so live demo DB stays clean.
    const cleanupScript = `
import os
from pathlib import Path
from sqlalchemy import create_engine, text

env_file = Path(r"${REPO_ROOT}") / ".env"
env = {}
for line in env_file.read_text(encoding="utf-8").splitlines():
    s = line.strip()
    if s and not s.startswith("#") and "=" in s:
        k, v = s.split("=", 1)
        env[k.strip()] = v.strip()

url = f"postgresql+psycopg://fuelnet:{env.get('POSTGRES_PASSWORD', 'fuelnet_dev_only')}@localhost:{env.get('POSTGRES_HOST_PORT', '5436')}/fuelnet"
eng = create_engine(url)
started = "${E2E_RUN_STARTED_AT}"
with eng.begin() as conn:
    scen_ids = [r[0] for r in conn.execute(text("SELECT id::text FROM fnp.simulation_scenarios WHERE scenario_name LIKE 'E2E Scenario %'")).all()]
    for sid in scen_ids:
        conn.execute(text("DELETE FROM fnp.jobs WHERE job_type='SCENARIO_EXACT_DISPATCH' AND payload->>'scenario_id'=:sid"), {"sid": sid})
        conn.execute(text("DELETE FROM fnp.simulation_dispatch_comparisons WHERE scenario_id=CAST(:sid AS uuid)"), {"sid": sid})
        conn.execute(text("DELETE FROM fnp.zoning_reviews WHERE scenario_id=CAST(:sid AS uuid)"), {"sid": sid})
        conn.execute(text("DELETE FROM fnp.simulation_scenarios WHERE id=CAST(:sid AS uuid)"), {"sid": sid})

    conn.execute(text("DELETE FROM fnp.zoning_reviews WHERE notes LIKE '%E2E%'"))

    run_ids = [r[0] for r in conn.execute(text("SELECT id::text FROM fnp.dispatch_runs WHERE created_at >= CAST(:st AS timestamptz)"), {"st": started}).all()]
    for rid in run_ids:
        conn.execute(text("DELETE FROM fnp.jobs WHERE job_type='DISPATCH_OPTIMIZATION' AND payload->>'dispatch_run_id'=:rid"), {"rid": rid})
        conn.execute(text("DELETE FROM fnp.dispatch_runs WHERE id=CAST(:rid AS uuid)"), {"rid": rid})

    st_cnt = conn.execute(text("SELECT COUNT(*) FROM fnp.stations")).scalar_one()
    assert st_cnt == 24, f"Expected 24 stations after E2E cleanup, got {st_cnt}"
`
    execFileSync(PYTHON_EXE, ['-c', cleanupScript], { stdio: 'inherit' })
  })

  test('1. Network Diagnostics (/) — scrubber, station switch, coverage toggle', async ({ page }) => {
    const assertClean = attachErrorGuards(page)
    await page.goto('/', { waitUntil: 'networkidle' })
    await expect(page.getByText('ESTIMATE · SYNTHETIC BASELINE')).toBeVisible()
    await expect(page.getByRole('tab', { name: /Stations \(24\)/i })).toBeVisible({ timeout: 15_000 })

    // Move time-scrubber slider to 17:00
    const slider = page.locator('input[type="range"]').first()
    await slider.fill('17')
    await slider.dispatchEvent('input')
    await expect(page.locator('.time-readout', { hasText: '17:00' })).toBeVisible({ timeout: 10_000 })

    // Switch station via Stations (24) directory tab
    await page.getByRole('tab', { name: /Stations \(24\)/i }).click()
    await page.locator('.station-row', { hasText: 'SYN-002' }).click()
    await expect(page.getByRole('tab', { name: /Inspector/i }).locator('.tab-code')).toHaveText('SYN-002')

    // Toggle Coverage Gap overlay on
    await page.getByRole('button', { name: /Coverage Gap Layer/i }).click()
    await expect(page.getByRole('button', { name: /Hide Coverage Gap/i })).toBeVisible({ timeout: 15_000 })
    assertClean()
  })

  test('2. Expansion Advisor (/expansion) — 3-option compare & conservation', async ({ page }) => {
    const assertClean = attachErrorGuards(page)
    await page.goto('/expansion', { waitUntil: 'networkidle' })
    await expect(page.getByText('ESTIMATE · SYNTHETIC BASELINE')).toBeVisible()
    await expect(page.getByText('Expand vs. Build Advisor')).toBeVisible()
    await expect(page.getByText('Low-Sales Reality Check')).toBeVisible({ timeout: 15_000 })

    await page.getByRole('button', { name: 'Compare 3 Options' }).click()
    await expect(page.getByText('Conservation: PASS')).toBeVisible({ timeout: 20_000 })
    assertClean()
  })

  test('3. Tanker Planner (/tanker-planner) — async dispatch run & worker polling', async ({ page }) => {
    const assertClean = attachErrorGuards(page)
    await page.goto('/tanker-planner', { waitUntil: 'networkidle' })
    await expect(page.getByText('ESTIMATE · SYNTHETIC BASELINE')).toBeVisible()
    await expect(page.getByText('Tanker Replenishment Planner')).toBeVisible()
    await expect(page.getByText(/Critical \(<12h TTS\)/i)).toBeVisible({ timeout: 15_000 })
    // Guest sees role-gate button instead of mutating dispatch CTA
    await expect(page.getByRole('button', { name: /Sign in \(Planner\) to Run Dispatch/i })).toBeVisible()
    await signInAs(page, 'admin', 'admin123')

    await page.getByRole('button', { name: 'Run Tanker Optimization' }).click()
    await expect(page.getByText('Audit: PASS')).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('.route-card').first()).toBeVisible({ timeout: 10_000 })
    assertClean()
  })

  test('4. What-If Simulator (/simulator) — coordinates, save, compare, zoning & exact OR-Tools', async ({ page }) => {
    const assertClean = attachErrorGuards(page)
    await page.goto('/simulator', { waitUntil: 'networkidle' })
    await expect(page.getByText('ESTIMATE · SYNTHETIC BASELINE')).toBeVisible()
    await expect(page.getByText('What-If New Station Simulator')).toBeVisible()

    // Deterministic coordinates (Seef secondary arterial)
    await page.getByTestId('sim-lon').fill('50.538')
    await page.getByTestId('sim-lat').fill('26.236')
    await page.getByRole('button', { name: 'Run at Coordinates' }).click()
    await expect(page.getByText(/Snapped:/i)).toBeVisible({ timeout: 15_000 })
    await expect(page.getByText('FAST_MARGINAL_ROUTE_ESTIMATE')).toBeVisible()
    await signInAs(page, 'admin', 'admin123')

    // Save E2E Scenario A
    await page.getByPlaceholder(/Scenario name/i).fill('E2E Scenario A')
    await page.getByRole('button', { name: 'Save Scenario' }).click()
    await expect(page.getByText("Saved immutable scenario 'E2E Scenario A'.")).toBeVisible({ timeout: 15_000 })

    // Adjust bays & save E2E Scenario B
    const gasSlider = page.locator('label.ctrl', { hasText: 'Shared Gasoline Bays' }).locator('input[type="range"]')
    await gasSlider.fill('4')
    await gasSlider.dispatchEvent('input')
    await page.waitForTimeout(600)
    await page.getByPlaceholder(/Scenario name/i).fill('E2E Scenario B')
    await page.getByRole('button', { name: 'Save Scenario' }).click()
    await expect(page.getByText("Saved immutable scenario 'E2E Scenario B'.")).toBeVisible({ timeout: 15_000 })

    // Compare both saved scenarios
    await page.locator('tr', { hasText: 'E2E Scenario A' }).locator('input[type="checkbox"]').check()
    await page.locator('tr', { hasText: 'E2E Scenario B' }).locator('input[type="checkbox"]').check()
    await page.getByRole('button', { name: /Compare Selected \(2\)/i }).click()
    await expect(page.getByText('Side-by-Side Scenario Comparison (Immutable Snapshots)')).toBeVisible({ timeout: 10_000 })

    // Append-only human zoning review transition
    await page.getByPlaceholder('Parcel / Block ref').fill('BLK-E2E-1')
    await page.getByPlaceholder('Reviewer notes').fill('E2E verification shortlist')
    await page.getByRole('button', { name: 'Record Review' }).click()
    await expect(page.locator('.audit-list li', { hasText: 'E2E verification shortlist' })).toBeVisible({ timeout: 10_000 })

    // Exact OR-Tools async comparison
    await page.getByRole('button', { name: 'Run Exact OR-Tools Comparison' }).click()
    await expect(page.locator('.exact-box', { hasText: 'Status: COMPLETED' })).toBeVisible({ timeout: 35_000 })
    assertClean()
  })

  test('5. Land Watch (/land-watch) — ingest & human zoning review', async ({ page }) => {
    const assertClean = attachErrorGuards(page)
    await page.goto('/land-watch', { waitUntil: 'networkidle' })
    await expect(page.getByText('ESTIMATE · SYNTHETIC BASELINE')).toBeVisible()
    await expect(page.getByText('Land & Growth Watch')).toBeVisible()
    await signInAs(page, 'admin', 'admin123')

    await page.getByRole('button', { name: 'Ingest Public Feed' }).click()
    await expect(page.getByText(/Ingested 6 articles · Validated 6/i)).toBeVisible({ timeout: 15_000 })
    await expect(page.locator('.sig-card').first()).toBeVisible()

    const firstCard = page.locator('.sig-card').first()
    await firstCard.getByRole('button', { name: 'Human Zoning Review' }).click()
    await firstCard.getByPlaceholder('Parcel / Block reference').fill('PARCEL-E2E-7')
    await firstCard.getByPlaceholder('Verification notes').fill('E2E Land Watch review check')
    await firstCard.getByRole('button', { name: 'Append Review' }).click()
    await expect(firstCard.locator('.audit li', { hasText: 'E2E Land Watch review check' })).toBeVisible({ timeout: 10_000 })
    assertClean()
  })

  test('6. Responsive overflow & mobile drawer across all 5 routes', async ({ page }) => {
    test.setTimeout(120_000)
    const assertClean = attachErrorGuards(page)
    const routes = ['/', '/expansion', '/tanker-planner', '/simulator', '/land-watch']
    const viewports = [
      { width: 1440, height: 900 },
      { width: 1024, height: 768 },
      { width: 768, height: 1024 },
      { width: 390, height: 844 },
    ]
    for (const route of routes) {
      await page.setViewportSize(viewports[0])
      await page.goto(route, { waitUntil: 'networkidle' })
      for (const vp of viewports) {
        await page.setViewportSize(vp)
        await page.waitForTimeout(250)
        const dims = await page.evaluate(() => ({
          scrollW: document.documentElement.scrollWidth,
          clientW: document.documentElement.clientWidth,
        }))
        expect(dims.scrollW, `Horizontal overflow on ${route} at ${vp.width}x${vp.height}: ${dims.scrollW} > ${dims.clientW}`).toBeLessThanOrEqual(dims.clientW)
      }
    }

    // Verify mobile slide-over navigation drawer opens & closes cleanly at 390x844
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto('/', { waitUntil: 'networkidle' })
    await page.getByRole('button', { name: 'Open navigation' }).click()
    await expect(page.locator('#primary-sidebar.open')).toBeVisible()
    await page.getByRole('button', { name: 'Close navigation' }).click()
    await expect(page.locator('#primary-sidebar.open')).toBeHidden()
    assertClean()
  })
})
