// The factory line, in 3D: tickets travel a declared track on a blueprint floor,
// pause at amber gates (a person acts), fan out into four parallel verify lanes,
// turn green once verified and leave as pull requests. The camera answers the pointer.
// Loaded lazily after first paint; renders one still frame when motion is off.
import * as THREE from 'three'

type Station = { x: number; name: string; gate?: boolean; lanes?: boolean }
const STATIONS: Station[] = [
  { x: -10, name: 'Intake' },
  { x: -7.4, name: 'Clarify' },
  { x: -4.9, name: 'Answers', gate: true },
  { x: -2.6, name: 'Spec' },
  { x: -0.3, name: '/approve', gate: true },
  { x: 2.0, name: 'Build' },
  { x: 4.7, name: 'Verify ×4', lanes: true },
  { x: 7.5, name: 'PR' },
  { x: 9.9, name: 'Review', gate: true },
]
const X0 = -12.5, X1 = 12.5
const LANE_IN = 3.4, LANE_OUT = 6.1, LANES = [-1.05, -0.35, 0.35, 1.05]
const GATE_HOLD = 0.85

function css(name: string) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || '#888' }
function laneZ(x: number, lane: number) {
  if (x <= LANE_IN || x >= LANE_OUT) return 0
  const k = x < (LANE_IN + LANE_OUT) / 2 ? (x - LANE_IN) / 0.9 : (LANE_OUT - x) / 0.9
  const e = Math.min(1, Math.max(0, k)); return LANES[lane] * (e * e * (3 - 2 * e))
}

export type FactoryLine = { dispose: () => void; setTheme: () => void }

export function mountFactoryLine(host: HTMLElement, labels: HTMLElement, opts: { still: boolean }): FactoryLine | null {
  const probe = document.createElement('canvas')
  if (!(probe.getContext('webgl2') || probe.getContext('webgl'))) return null

  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance' })
  renderer.setPixelRatio(Math.min(devicePixelRatio, 1.75))
  renderer.outputColorSpace = THREE.SRGBColorSpace
  host.appendChild(renderer.domElement)
  renderer.domElement.setAttribute('aria-hidden', 'true')

  const scene = new THREE.Scene()
  const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 200)
  const world = new THREE.Group(); scene.add(world)

  const mats = {
    plan: new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.95 }),
    planDim: new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.35 }),
    gate: new THREE.MeshBasicMaterial({ transparent: true, opacity: 1 }),
    grid: new THREE.LineBasicMaterial({ transparent: true, opacity: 0.55 }),
    gridStrong: new THREE.LineBasicMaterial({ transparent: true, opacity: 0.8 }),
    card: new THREE.MeshStandardMaterial({ roughness: 0.55, metalness: 0.05 }),
    edge: new THREE.LineBasicMaterial({}),
    edgePass: new THREE.LineBasicMaterial({}),
    shadow: new THREE.MeshBasicMaterial({ color: 0x000000, transparent: true, opacity: 0.18, depthWrite: false }),
  }
  scene.add(new THREE.AmbientLight(0xffffff, 1.6))
  const sun = new THREE.DirectionalLight(0xffffff, 1.6); sun.position.set(-4, 10, 6); scene.add(sun)

  // blueprint floor: 1-unit grid with a stronger 5-unit grid
  const grid = (step: number, mat: THREE.LineBasicMaterial) => {
    const pts: number[] = []
    // the floor stops a little in front of the line: less empty grid under it
    for (let x = -30; x <= 30; x += step) pts.push(x, 0, -14, x, 0, 7)
    for (let z = -14; z <= 7; z += step) pts.push(-30, 0, z, 30, 0, z)
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(pts, 3))
    return new THREE.LineSegments(g, mat)
  }
  world.add(grid(1, mats.grid), grid(5, mats.gridStrong))

  // the track: one main line, four lanes through Verify
  const tube = (pts: THREE.Vector3[], r: number, m: THREE.Material) =>
    new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts), 120, r, 6), m)
  world.add(tube([new THREE.Vector3(X0, 0.02, 0), new THREE.Vector3(LANE_IN, 0.02, 0)], 0.035, mats.plan))
  world.add(tube([new THREE.Vector3(LANE_OUT, 0.02, 0), new THREE.Vector3(X1, 0.02, 0)], 0.035, mats.plan))
  LANES.forEach((_, i) => {
    const pts: THREE.Vector3[] = []
    for (let x = LANE_IN; x <= LANE_OUT + 0.001; x += 0.1) pts.push(new THREE.Vector3(x, 0.02, laneZ(x, i)))
    world.add(tube(pts, 0.022, mats.planDim))
  })

  // stations: rings the tickets pass through; gates are amber
  const rings = STATIONS.map(s => {
    const r = new THREE.Mesh(new THREE.TorusGeometry(s.lanes ? 1.55 : 0.62, s.gate ? 0.07 : 0.045, 12, 64), s.gate ? mats.gate : mats.plan)
    r.position.set(s.x, s.lanes ? 0.0 : 0.62, 0); r.rotation.y = Math.PI / 2
    if (s.lanes) { r.rotation.x = Math.PI / 2; r.scale.set(1, 1, 1) }
    world.add(r); return r
  })

  // tickets
  const cardGeo = new THREE.BoxGeometry(0.72, 0.06, 0.48)
  const edgeGeo = new THREE.EdgesGeometry(cardGeo)
  const shadowGeo = new THREE.PlaneGeometry(0.82, 0.58)
  type Ticket = { g: THREE.Group; edge: THREE.LineSegments; x: number; lane: number; hold: number; passed: Set<number>; verified: boolean; live: boolean }
  const tickets: Ticket[] = []
  for (let i = 0; i < 14; i++) {
    const g = new THREE.Group()
    const card = new THREE.Mesh(cardGeo, mats.card); card.position.y = 0.32
    const edge = new THREE.LineSegments(edgeGeo, mats.edge); edge.position.y = 0.32
    const sh = new THREE.Mesh(shadowGeo, mats.shadow); sh.rotation.x = -Math.PI / 2; sh.position.y = 0.03
    g.add(sh, card, edge); world.add(g)
    tickets.push({ g, edge, x: X0 - i * 1.7, lane: i % 4, hold: 0, passed: new Set(), verified: false, live: true })
  }

  const setTheme = () => {
    mats.plan.color.set(css('--plan')); mats.planDim.color.set(css('--plan'))
    mats.gate.color.set(css('--gate'))
    mats.grid.color.set(css('--plan')); mats.gridStrong.color.set(css('--plan'))
    const dark = document.documentElement.dataset.theme !== 'light'
    mats.grid.opacity = dark ? 0.1 : 0.12; mats.gridStrong.opacity = dark ? 0.2 : 0.22
    mats.card.color.set(dark ? '#1c2840' : '#ffffff')
    mats.edge.color.set(css('--plan')); mats.edgePass.color.set(css('--pass'))
    mats.shadow.opacity = dark ? 0.35 : 0.1
    const f0 = scene.fog instanceof THREE.Fog ? scene.fog : null   // keep the distance-fitted range on theme change
    scene.fog = new THREE.Fog(new THREE.Color(css('--bg')), f0?.near ?? 22, f0?.far ?? 44)
    labels.querySelectorAll<HTMLElement>('[data-st]').forEach(l => l.style.color = '')
  }
  setTheme()

  // DOM labels projected from 3D
  labels.innerHTML = STATIONS.map((s, i) => `<span class="fl-label${s.gate ? ' is-gate' : ''}" data-st="${i}"${s.gate || s.lanes || i === 0 ? '' : ' data-minor'}>${s.name}</span>`).join('')
  const labelEls = [...labels.querySelectorAll<HTMLElement>('.fl-label')]

  let w = 1, h = 1
  const resize = () => {
    const r = host.getBoundingClientRect(); w = Math.max(1, r.width); h = Math.max(1, r.height)
    renderer.setSize(w, h, false); camera.aspect = w / h
    // keep the whole line in frame: pull back on narrow aspect ratios
    // wide screens (>=1600) mask the stage's left 22%: fit the line into the rest and centre it there
    const wide = matchMedia('(min-width: 1280px)').matches
    const dist = wide
      ? THREE.MathUtils.clamp(57 / camera.aspect, 16, 64)
      : THREE.MathUtils.clamp((w < 700 ? 44 : 31) / camera.aspect, 15, 64)
    const off = wide ? 0.13 * dist * Math.tan(THREE.MathUtils.degToRad(15)) * camera.aspect : 0
    // phones look down more steeply so the narrow strip still shows the floor and the gates
    const pitch = w < 700 ? [0.78, 0.66] : [0.55, 0.86]
    if (wide) {
      // wide screens: a three-quarter view down the line, Intake near and Review far, so it fills the column
      const d = THREE.MathUtils.clamp(44 / Math.min(camera.aspect, 1.6), 20, 48)
      camera.position.set(-d * 0.5, d * 0.44, d * 0.72); camera.lookAt(-1.1, 0, -0.4)
    } else {
      camera.position.set(0.4 - off, dist * pitch[0], dist * pitch[1]); camera.lookAt(-off, 0, 1.6)
    }
    // fog starts just behind the line whatever the camera distance, so a far camera doesn't wash it out
    if (scene.fog instanceof THREE.Fog) { scene.fog.near = dist + 2; scene.fog.far = dist + 18 }
    camera.updateProjectionMatrix()
  }
  resize()
  let rt = 0
  const ro = new ResizeObserver(() => { clearTimeout(rt); rt = window.setTimeout(resize, 120) }); ro.observe(host)

  // pointer parallax (fine pointers only), eased
  const target = { x: 0, y: 0 }, cur = { x: 0, y: 0 }
  const onMove = (e: PointerEvent) => {
    if (e.pointerType !== 'mouse') return
    const r = host.getBoundingClientRect()
    target.x = ((e.clientX - r.left) / r.width - 0.5); target.y = ((e.clientY - r.top) / r.height - 0.5)
  }
  window.addEventListener('pointermove', onMove, { passive: true })

  const v = new THREE.Vector3()
  const place = (t: Ticket) => {
    const z = laneZ(t.x, t.lane)
    t.g.position.set(t.x, 0, z)
    const fade = t.x < X0 + 1.5 ? (t.x - X0) / 1.5 : t.x > X1 - 1.5 ? (X1 - t.x) / 1.5 : 1
    t.g.scale.setScalar(Math.max(0.001, Math.min(1, fade)))
  }
  const step = (dt: number, time: number) => {
    // move tickets front to back so queues form behind a held ticket
    const order = [...tickets].sort((a, b) => b.x - a.x)
    order.forEach((t, idx) => {
      if (t.hold > 0) { t.hold -= dt; return }
      let nx = t.x + dt * 1.55
      const ahead = order.slice(0, idx).find(o => Math.abs(laneZ(o.x, o.lane) - laneZ(nx, t.lane)) < 0.3 && o.x > t.x)
      if (ahead && ahead.x - nx < 0.95) nx = Math.max(t.x, ahead.x - 0.95)
      STATIONS.forEach((s, i) => {
        if (s.gate && t.x < s.x && nx >= s.x && !t.passed.has(i)) { nx = s.x; t.hold = GATE_HOLD; t.passed.add(i); rings[i].userData.pulse = time }
      })
      if (!t.verified && nx > LANE_OUT - 0.3) { t.verified = true; t.edge.material = mats.edgePass }
      t.x = nx
      if (t.x > X1) { t.x = Math.min(X0, ...tickets.map(o => o.x)) - 1.6; t.passed.clear(); t.verified = false; t.edge.material = mats.edge }
    })
    tickets.forEach(place)
    rings.forEach(r => { const p = r.userData.pulse ? Math.max(0, 1 - (time - r.userData.pulse) / 0.6) : 0; const s = 1 + p * 0.18; if (!STATIONS[rings.indexOf(r)].lanes) r.scale.setScalar(s) })
    cur.x += (target.x - cur.x) * 0.06; cur.y += (target.y - cur.y) * 0.06
    world.rotation.y = cur.x * 0.045; world.rotation.x = cur.y * 0.03
  }
  const drawLabels = () => {
    STATIONS.forEach((s, i) => {
      v.set(s.x, s.lanes ? 1.95 : 1.45, 0).applyMatrix4(world.matrixWorld).project(camera)
      const x = (v.x * 0.5 + 0.5) * w, y = (-v.y * 0.5 + 0.5) * h
      // keep every label inside the stage with a 16px margin (labels are centred on x)
      const half = labelEls[i].offsetWidth / 2
      const cx = Math.min(Math.max(x, half + 16), w - half - 16)
      labelEls[i].style.transform = `translate3d(${cx.toFixed(1)}px, ${y.toFixed(1)}px, 0) translate(-50%, -100%)`
    })
  }

  // a still: tickets spread along the line, the first ones already verified
  tickets.forEach((t, i) => { t.x = X1 - 1.6 - i * 1.75; if (t.x > LANE_OUT) { t.verified = true; t.edge.material = mats.edgePass } })
  step(0, 0); scene.updateMatrixWorld(); renderer.render(scene, camera); drawLabels()

  let raf = 0, last = 0, visible = true, frames = 0, slowSum = 0, stopped = opts.still
  const loop = (now: number) => {
    raf = requestAnimationFrame(loop)
    if (!visible || document.hidden) { last = now; return }
    const dt = last ? Math.min(0.05, (now - last) / 1000) : 0.016; last = now
    if (frames < 30) { frames++; slowSum += dt; if (frames === 30 && slowSum / 30 > 1 / 40) { cancelAnimationFrame(raf); stopped = true; return } }
    step(dt, now / 1000); scene.updateMatrixWorld(); renderer.render(scene, camera); drawLabels()
  }
  const io = new IntersectionObserver(([e]) => { visible = e.isIntersecting }); io.observe(host)
  if (!stopped) raf = requestAnimationFrame(loop)

  return {
    setTheme: () => { setTheme(); if (stopped) { renderer.render(scene, camera) } },
    dispose: () => {
      cancelAnimationFrame(raf); io.disconnect(); ro.disconnect(); clearTimeout(rt)
      window.removeEventListener('pointermove', onMove)
      scene.traverse(o => { const m = o as THREE.Mesh; m.geometry?.dispose?.() })
      Object.values(mats).forEach(m => m.dispose())
      renderer.dispose(); renderer.domElement.remove(); labels.innerHTML = ''
    },
  }
}
