// Render scripts/diagrams/guardian_architecture.html to PNG with headless Chrome (CDP).
//
//   node scripts/diagrams/render_guardian_architecture.mjs
//
// Output (device scale 2):
//   artifacts/quality/guardian/figures/kien_truc_nguoi_gac.png            1920x1080 CSS px
// The page runs a layout check (text overflow, overlaps, edges through boxes or text,
// edge crossings); its findings are printed and the exit code is 1 when there are any.
// Needs Node 22+ (global WebSocket) and Chrome at CHROME or the default Windows path.
import { spawn } from 'node:child_process'
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const ROOT = resolve(HERE, '..', '..')
const HTML = join(HERE, 'guardian_architecture.html')
const OUT_DIR = join(ROOT, 'artifacts', 'quality', 'guardian', 'figures')
const CHROME = process.env.CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const PORT = 9414
const SCALE = 2
const VERSIONS = {
  slide: { query: '', w: 1920, h: 1080, out: 'kien_truc_nguoi_gac.png' },
}
const wanted = process.argv.slice(2).filter((a) => VERSIONS[a])
const versions = wanted.length ? wanted : Object.keys(VERSIONS)

mkdirSync(OUT_DIR, { recursive: true })
const profile = mkdtempSync(join(tmpdir(), 'guardian-diagram-'))
const chrome = spawn(CHROME, [
  '--headless=new', `--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`,
  '--no-first-run', '--no-default-browser-check', '--hide-scrollbars', '--window-size=1920,1600', 'about:blank',
], { stdio: 'ignore' })
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const hardStop = setTimeout(() => { console.error('timeout'); chrome.kill(); process.exit(2) }, 90000)

let wsUrl
for (let i = 0; i < 80 && !wsUrl; i++) {
  try {
    const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json()
    wsUrl = list.find((t) => t.type === 'page')?.webSocketDebuggerUrl
  } catch { /* not up yet */ }
  if (!wsUrl) await sleep(250)
}
const ws = new WebSocket(wsUrl)
await new Promise((r) => ws.addEventListener('open', r))
let id = 0
const pending = new Map()
ws.addEventListener('message', (ev) => {
  const msg = JSON.parse(ev.data)
  if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id) }
  if (msg.method === 'Runtime.exceptionThrown') console.error('page exception:', msg.params.exceptionDetails.exception?.description)
})
const send = (method, params = {}) => new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })) })
const evaluate = async (expr) => (await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true })).result?.result?.value
await send('Runtime.enable')
await send('Page.enable')

let problems = 0
for (const name of versions) {
  const v = VERSIONS[name]
  await send('Emulation.setDeviceMetricsOverride', { width: v.w, height: v.h, deviceScaleFactor: SCALE, mobile: false })
  await send('Page.navigate', { url: pathToFileURL(HTML).href + v.query })
  for (let i = 0; i < 60 && !(await evaluate('window.__done === true')); i++) await sleep(200)
  await sleep(300)
  const report = (await evaluate('JSON.stringify(window.__report || ["no report"])')) || '["no report"]'
  const issues = JSON.parse(report)
  problems += issues.length
  console.log(`${name}: ${issues.length} layout issue(s)`)
  for (const s of issues) console.log('  - ' + s)
  const shot = await send('Page.captureScreenshot', { format: 'png', clip: { x: 0, y: 0, width: v.w, height: v.h, scale: 1 } })
  const out = join(OUT_DIR, v.out)
  writeFileSync(out, Buffer.from(shot.result.data, 'base64'))
  console.log(`  wrote ${out}`)
}
clearTimeout(hardStop)
ws.close()
chrome.kill()
process.exit(problems ? 1 : 0)
