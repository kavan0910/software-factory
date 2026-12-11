// The hero: the factory floor on a night shift, and the blueprint underneath it.
//
// Tickets ride a conveyor through real stations: they wait at amber gates until a person
// acts, collect a file at each handoff (spec, plan, diff, report), are checked by four
// verifiers in parallel and leave as pull requests.
//
// Signature (signature-effects.md #2, blueprint reveal): the pointer is an inspection lens.
// Inside it every solid fragment is discarded and the same scene is drawn as its blueprint,
// with each station's line from stages/blueprint.yaml. The factory is defined as code;
// the lens shows that the plan and the machine are the same thing.
//
// Loaded lazily after first paint. Still frame under reduced motion; falls back to the
// still if the first 30 frames are slow. Renders only while visible.
import * as THREE from 'three'

export type FloorStatus = { text: string; human: boolean; station: string }
export type FloorApi = { dispose: () => void; setTheme: () => void; setBlueprint: (on: boolean) => void; setLensBase: (r: number | null) => void }
type Opts = {
  still: boolean
  intro: boolean
  coarse: boolean
  onStatus: (s: FloorStatus) => void
}

type Kind = 'intake' | 'station' | 'gate' | 'press' | 'verify' | 'pr'
type St = { key: string; name: string; x: number; kind: Kind; hold: number; yaml: string; say: string }
const ST: St[] = [
  { key: 'intake', name: 'Intake', x: -11.7, kind: 'intake', hold: 0, yaml: 'intake: jira, every 3m', say: 'picked up by the poller' },
  { key: 'clarify', name: 'Clarify', x: -9.3, kind: 'station', hold: 0.6, yaml: 'clarify: [pm, tpm]', say: 'PM and TPM draft questions' },
  { key: 'answers', name: 'Answers', x: -6.9, kind: 'gate', hold: 1.6, yaml: 'answers: gate(creator)', say: 'waiting on the creator’s answers' },
  { key: 'spec', name: 'Spec', x: -4.5, kind: 'station', hold: 0.6, yaml: 'spec: given/when/then', say: 'spec written, 15 lines or fewer' },
  { key: 'approve', name: '/approve', x: -2.1, kind: 'gate', hold: 1.8, yaml: 'approve: gate(creator)', say: 'waiting at /approve' },
  { key: 'plan', name: 'Plan', x: 0.3, kind: 'station', hold: 0.6, yaml: 'plan: lead → plan.json', say: 'the Lead wrote plan.json' },
  { key: 'build', name: 'Build', x: 2.8, kind: 'press', hold: 1.1, yaml: 'implement: dev, tests first', say: 'Dev writes the tests, then the diff' },
  { key: 'verify', name: 'Verify ×4', x: 5.6, kind: 'verify', hold: 1.7, yaml: 'verify: parallel(qa, e2e, perf, sec)', say: 'four verifiers running in parallel' },
  { key: 'pr', name: 'Pull request', x: 8.3, kind: 'pr', hold: 0.6, yaml: 'pr: report.md attached', say: 'PR opened with the Lead’s report' },
  { key: 'review', name: 'Review', x: 10.8, kind: 'gate', hold: 2.0, yaml: 'review: gate(reviewer)', say: 'waiting on a reviewer' },
]
const X0 = -13.8, X1 = 13.6, SPEED = 1.3, GAP = 1.18, BELT_W = 1.15
const PLATE_AT: Record<string, number> = { spec: 0, plan: 1, build: 2, pr: 3 }   // station key → plate index

const css = (n: string) => getComputedStyle(document.documentElement).getPropertyValue(n).trim() || '#888'
const ease = (t: number) => 1 - Math.pow(1 - Math.min(1, Math.max(0, t)), 3)

export function mountFloor(host: HTMLElement, labels: HTMLElement, lensEl: HTMLElement, tagEl: HTMLElement, opts: Opts): FloorApi | null {
  const probe = document.createElement('canvas')
  if (!(probe.getContext('webgl2') || probe.getContext('webgl'))) return null

  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance' })
  const dpr = Math.min(devicePixelRatio || 1, 1.75)
  renderer.setPixelRatio(dpr)
  renderer.outputColorSpace = THREE.SRGBColorSpace
  renderer.toneMapping = THREE.ACESFilmicToneMapping
  renderer.toneMappingExposure = 1.05
  host.appendChild(renderer.domElement)
  renderer.domElement.setAttribute('aria-hidden', 'true')

  let stopped = opts.still
  const scene = new THREE.Scene()
  const camera = new THREE.PerspectiveCamera(28, 1, 0.1, 200)
  const world = new THREE.Group(); scene.add(world)

  // ---------- the lens: solids are discarded inside it, the blueprint outside it ----------
  const uLens = { value: new THREE.Vector3(-1e4, -1e4, 0) }
  const patch = <M extends THREE.Material>(m: M, inside: boolean): M => {
    m.onBeforeCompile = sh => {
      sh.uniforms.uLens = uLens
      sh.fragmentShader = 'uniform vec3 uLens;\n' + sh.fragmentShader.replace(
        'void main() {',
        `void main() {\n  if (distance(gl_FragCoord.xy, uLens.xy) ${inside ? '>' : '<'} uLens.z) discard;`,
      )
    }
    m.customProgramCacheKey = () => (inside ? 'lens-in' : 'lens-out')
    return m
  }

  const M = {
    floor: patch(new THREE.MeshStandardMaterial({ roughness: 0.92, metalness: 0.05 }), false),
    floorGrid: patch(new THREE.LineBasicMaterial({ transparent: true }), false),
    metal: patch(new THREE.MeshStandardMaterial({ roughness: 0.42, metalness: 0.65 }), false),
    metalDark: patch(new THREE.MeshStandardMaterial({ roughness: 0.6, metalness: 0.5 }), false),
    belt: patch(new THREE.MeshStandardMaterial({ roughness: 0.85, metalness: 0.15 }), false),
    screen: patch(new THREE.MeshBasicMaterial({ transparent: true }), false),
    paper: patch(new THREE.MeshStandardMaterial({ roughness: 0.7, metalness: 0 }), false),
    plateSpec: patch(new THREE.MeshStandardMaterial({ roughness: 0.7 }), false),
    platePlan: patch(new THREE.MeshStandardMaterial({ roughness: 0.6 }), false),
    plateCode: patch(new THREE.MeshStandardMaterial({ roughness: 0.6 }), false),
    plateReport: patch(new THREE.MeshStandardMaterial({ roughness: 0.6 }), false),
    edge: patch(new THREE.LineBasicMaterial({}), false),
    edgePass: patch(new THREE.LineBasicMaterial({}), false),
    shadow: patch(new THREE.MeshBasicMaterial({ color: 0x000000, transparent: true, depthWrite: false }), false),
    // blueprint (inside the lens)
    bpBg: patch(new THREE.MeshBasicMaterial({ depthWrite: false }), true),
    bpGrid: patch(new THREE.LineBasicMaterial({ transparent: true }), true),
    bpGridMajor: patch(new THREE.LineBasicMaterial({ transparent: true }), true),
    bpLine: patch(new THREE.LineBasicMaterial({ transparent: true }), true),
    bpGate: patch(new THREE.LineBasicMaterial({ transparent: true }), true),
  }
  const lampMats: THREE.MeshBasicMaterial[] = []
  const lamp = () => { const m = patch(new THREE.MeshBasicMaterial({}), false); lampMats.push(m); return m }

  // soft glow sprite for lamps (additive, drawn in both views)
  const glowTex = (() => {
    const c = document.createElement('canvas'); c.width = c.height = 128
    const g = c.getContext('2d')!; const r = g.createRadialGradient(64, 64, 0, 64, 64, 64)
    r.addColorStop(0, 'rgba(255,255,255,1)'); r.addColorStop(0.25, 'rgba(255,255,255,.45)'); r.addColorStop(1, 'rgba(255,255,255,0)')
    g.fillStyle = r; g.fillRect(0, 0, 128, 128)
    const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return t
  })()
  const glow = (size: number) => {
    const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: glowTex, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, opacity: 0 }))
    s.scale.setScalar(size); return s
  }

  // every solid gets a blueprint twin: its edges, drawn only inside the lens
  const solid = (geo: THREE.BufferGeometry, mat: THREE.Material, bp: THREE.LineBasicMaterial | null = M.bpLine) => {
    const m = new THREE.Mesh(geo, mat)
    if (bp) m.add(new THREE.LineSegments(new THREE.EdgesGeometry(geo, 25), bp))
    return m
  }
  const box = (w: number, h: number, d: number) => new THREE.BoxGeometry(w, h, d)

  // ---------- lights ----------
  scene.add(new THREE.AmbientLight(0xffffff, 0.5))
  const hemi = new THREE.HemisphereLight(0x9db8ff, 0x0b0d12, 0.9); scene.add(hemi)
  const key = new THREE.DirectionalLight(0xffffff, 2.2); key.position.set(-7, 13, 9); scene.add(key)
  const rim = new THREE.DirectionalLight(0x8fb0ff, 0.9); rim.position.set(8, 6, -10); scene.add(rim)

  // ---------- floor: solid concrete outside the lens, blueprint paper inside ----------
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(90, 60), M.floor); floor.rotation.x = -Math.PI / 2; world.add(floor)
  const bpFloor = new THREE.Mesh(new THREE.PlaneGeometry(90, 60), M.bpBg); bpFloor.rotation.x = -Math.PI / 2; bpFloor.position.y = 0.001; bpFloor.renderOrder = -1; world.add(bpFloor)
  const gridLines = (step: number, mat: THREE.LineBasicMaterial, y: number) => {
    const p: number[] = []
    for (let x = -36; x <= 36; x += step) p.push(x, y, -24, x, y, 14)
    for (let z = -24; z <= 14; z += step) p.push(-36, y, z, 36, y, z)
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(p, 3))
    return new THREE.LineSegments(g, mat)
  }
  world.add(gridLines(2, M.floorGrid, 0.004), gridLines(0.5, M.bpGrid, 0.006), gridLines(2.5, M.bpGridMajor, 0.007))

  // dimension line along the belt (blueprint only): the declared path, with ticks at stations
  {
    const p: number[] = [X0, 0.01, 1.55, X1, 0.01, 1.55]
    ST.forEach(s => p.push(s.x, 0.01, 1.35, s.x, 0.01, 1.75))
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(p, 3))
    world.add(new THREE.LineSegments(g, M.bpLine))
  }

  // ---------- the conveyor ----------
  const beltLen = X1 - X0
  const slat = (() => {
    const c = document.createElement('canvas'); c.width = 64; c.height = 64
    const g = c.getContext('2d')!
    g.fillStyle = '#fff'; g.fillRect(0, 0, 64, 64); g.fillStyle = '#9aa3b2'; g.fillRect(0, 0, 6, 64)
    const t = new THREE.CanvasTexture(c); t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(beltLen * 2.2, 1); t.colorSpace = THREE.SRGBColorSpace
    t.anisotropy = 8; return t
  })()
  M.belt.map = slat
  const beltTop = solid(box(beltLen, 0.06, BELT_W), M.belt); beltTop.position.set((X0 + X1) / 2, 0.42, 0); world.add(beltTop)
  const beltBody = solid(box(beltLen, 0.26, BELT_W + 0.08), M.metalDark); beltBody.position.set((X0 + X1) / 2, 0.26, 0); world.add(beltBody)
  for (const z of [-1, 1]) {
    const rail = solid(box(beltLen, 0.08, 0.06), M.metal); rail.position.set((X0 + X1) / 2, 0.5, z * (BELT_W / 2 + 0.06)); world.add(rail)
  }
  for (let x = X0 + 0.6; x < X1; x += 2.4) for (const z of [-1, 1]) {
    const leg = solid(box(0.1, 0.16, 0.1), M.metalDark); leg.position.set(x, 0.08, z * 0.5); world.add(leg)
  }
  const shadowPlane = (w: number, d: number, x: number, z: number, o = 1) => {
    const s = new THREE.Mesh(new THREE.PlaneGeometry(w, d), M.shadow); s.rotation.x = -Math.PI / 2; s.position.set(x, 0.008, z); s.userData.o = o; world.add(s); return s
  }
  shadowPlane(beltLen + 0.6, 2.2, (X0 + X1) / 2, 0.15, 1)

  // ---------- stations ----------
  type Rig = { st: St; held: number; arm?: THREE.Object3D; armA: number; piston?: THREE.Object3D; pistonY: number; lamps: { mat: THREE.MeshBasicMaterial; glow: THREE.Sprite; on: number; kind: 'gate' | 'pass' | 'plan' }[]; light?: THREE.PointLight; beam?: THREE.Mesh; pool: THREE.Mesh; poolOn: number }
  const rigs: Rig[] = []
  const gantry = (x: number, h: number, span: number, beamW = 0.24) => {
    const g = new THREE.Group(); g.position.x = x
    for (const z of [-1, 1]) { const p = solid(box(0.16, h, 0.16), M.metal); p.position.set(0, h / 2, z * span / 2); g.add(p) }
    const beam = solid(box(beamW, 0.2, span + 0.16), M.metal); beam.position.set(0, h, 0); g.add(beam)
    const scr = solid(box(0.03, 0.12, span * 0.62), M.screen, null); scr.position.set(beamW / 2 + 0.016, h, 0); g.add(scr)
    shadowPlane(beamW + 0.5, span + 0.6, x, 0, 0.7)
    world.add(g); return g
  }
  ST.forEach(st => {
    // a pool of light on the floor under each station: brighter while it works, amber while a gate holds
    const pool = new THREE.Mesh(new THREE.PlaneGeometry(st.kind === 'verify' || st.kind === 'press' ? 4.2 : 3.4, 3.4), patch(new THREE.MeshBasicMaterial({ map: glowTex, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, opacity: 0.2 }), false))
    pool.rotation.x = -Math.PI / 2; pool.position.set(st.x, 0.012, 0.2); world.add(pool)
    const rig: Rig = { st, held: 0, armA: 0, pistonY: 0, lamps: [], pool, poolOn: 0 }
    if (st.kind === 'intake') {
      // a hopper the tickets drop out of
      const g = new THREE.Group(); g.position.set(st.x, 0, 0)
      const hop = solid(new THREE.CylinderGeometry(1.05, 0.55, 0.9, 4, 1, true), M.metal); hop.rotation.y = Math.PI / 4; hop.position.y = 1.55; g.add(hop)
      const neck = solid(box(0.72, 0.5, 0.72), M.metalDark); neck.position.y = 0.95; g.add(neck)
      for (const z of [-1, 1]) { const p = solid(box(0.12, 1.9, 0.12), M.metal); p.position.set(0, 0.95, z * 0.85); g.add(p) }
      world.add(g); shadowPlane(1.6, 2.2, st.x, 0, 0.8)
    } else if (st.kind === 'gate') {
      const g = gantry(st.x, 1.55, 1.75, 0.18)
      // barrier arm, pivoting at the far post
      const pivot = new THREE.Group(); pivot.position.set(0.18, 0.82, -0.86); g.add(pivot)
      const arm = solid(box(0.07, 0.07, 1.62), lamp()); arm.position.z = 0.81; pivot.add(arm)
      rig.arm = pivot
      const armMat = arm.material as THREE.MeshBasicMaterial
      rig.lamps.push({ mat: armMat, glow: glow(0), on: 1, kind: 'gate' })
      // beacon
      const bMat = lamp()
      const beacon = solid(new THREE.CylinderGeometry(0.11, 0.11, 0.2, 16), bMat); beacon.position.set(0, 1.78, -0.86); g.add(beacon)
      const gl = glow(1.6); gl.position.set(0, 1.8, -0.86); g.add(gl)
      rig.lamps.push({ mat: bMat, glow: gl, on: 0, kind: 'gate' })
      const L = new THREE.PointLight(0xffb547, 0, 5.5, 1.6); L.position.set(0, 1.4, 0); g.add(L); rig.light = L
    } else if (st.kind === 'press') {
      const g = gantry(st.x, 2.3, 1.9, 0.5)
      const piston = new THREE.Group(); piston.position.y = 1.7; g.add(piston)
      const rod = solid(box(0.14, 0.8, 0.14), M.metal); rod.position.y = 0.2; piston.add(rod)
      const head = solid(box(0.86, 0.16, 0.66), M.metalDark); head.position.y = -0.22; piston.add(head)
      rig.piston = piston
      const lm = lamp(); const strip = solid(box(0.5, 0.03, 0.7), lm, null); strip.position.set(0, 2.18, 0); g.add(strip)
      const gl = glow(1.4); gl.position.set(0, 2.05, 0); g.add(gl)
      rig.lamps.push({ mat: lm, glow: gl, on: 0, kind: 'plan' })
    } else if (st.kind === 'verify') {
      const g = gantry(st.x, 1.75, 1.9, 0.9)
      ;[-0.66, -0.22, 0.22, 0.66].forEach(z => {
        const head = solid(box(0.34, 0.18, 0.26), M.metalDark); head.position.set(0, 1.55, z); g.add(head)
        const lm = lamp(); const l = solid(new THREE.SphereGeometry(0.06, 12, 8), lm, null); l.position.set(0.46, 1.75, z); g.add(l)
        const gl = glow(0.9); gl.position.set(0.46, 1.75, z); g.add(gl)
        rig.lamps.push({ mat: lm, glow: gl, on: 0, kind: 'pass' })
      })
      // the scan: a thin sheet of light sweeping the ticket
      const beam = new THREE.Mesh(new THREE.PlaneGeometry(0.03, 1.9), patch(new THREE.MeshBasicMaterial({ transparent: true, opacity: 0, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide }), false))
      beam.rotation.x = -Math.PI / 2; beam.position.set(0, 0.62, 0); g.add(beam); rig.beam = beam
    } else {
      const g = gantry(st.x, 1.45, 1.6)
      const lm = lamp(); const strip = solid(box(0.18, 0.03, 1.1), lm, null); strip.position.set(0, 1.34, 0); g.add(strip)
      const gl = glow(1.1); gl.position.set(0, 1.3, 0); g.add(gl)
      rig.lamps.push({ mat: lm, glow: gl, on: 0, kind: st.kind === 'pr' ? 'pass' : 'plan' })
    }
    rigs.push(rig)
  })
  // the end of the line: a tray for merged work
  { const tray = solid(box(1.3, 0.1, 1.5), M.metalDark); tray.position.set(X1 + 0.6, 0.2, 0); world.add(tray) }

  // ---------- tickets ----------
  const base = box(0.78, 0.05, 0.54), baseEdges = new THREE.EdgesGeometry(base)
  const plateGeo = box(0.7, 0.032, 0.46)
  const plateMats = [M.plateSpec, M.platePlan, M.plateCode, M.plateReport]
  type T = { g: THREE.Group; edge: THREE.LineSegments; plates: THREE.Mesh[]; x: number; hold: number; at: number; passed: Set<number>; pass: boolean; id: string }
  const tickets: T[] = []
  const N = 10
  for (let i = 0; i < N; i++) {
    const g = new THREE.Group()
    const card = solid(base, M.paper); card.position.y = 0.48; g.add(card)
    const edge = new THREE.LineSegments(baseEdges, M.edge); edge.position.y = 0.48; g.add(edge)
    const plates = plateMats.map((m, k) => { const p = solid(plateGeo, m); p.position.y = 0.52 + k * 0.042; p.visible = false; g.add(p); return p })
    world.add(g)
    tickets.push({ g, edge, plates, x: 0, hold: 0, at: -1, passed: new Set(), pass: false, id: `FACT-${i < 3 ? 9 + i : i === 3 ? 12 : 10 + i}` })
  }
  const reset = (t: T, x: number) => {
    t.x = x; t.hold = 0; t.at = -1; t.passed.clear(); t.pass = false; t.edge.material = M.edge
    t.plates.forEach(p => (p.visible = false))
  }
  // a believable mid-shift state: tickets spread along the line with what they would have collected
  const seed = () => {
    tickets.forEach((t, i) => {
      reset(t, X1 - 1.6 - i * 2.7)
      ST.forEach((s, k) => {
        if (s.x < t.x) {
          t.passed.add(k)
          if (s.key in PLATE_AT) t.plates[PLATE_AT[s.key]].visible = true
          if (s.kind === 'verify') { t.pass = true; t.edge.material = M.edgePass }
        }
      })
    })
  }
  seed()
  const tracked = tickets[3]

  // ---------- theme ----------
  const setTheme = () => {
    dark = document.documentElement.dataset.theme !== 'light'
    const plan = css('--plan'), gate = css('--gate'), pass = css('--pass')
    M.floor.color.set(css('--floor')); M.floorGrid.color.set(plan); M.floorGrid.opacity = dark ? 0.05 : 0.08
    M.metal.color.set(css('--metal')); M.metalDark.color.set(css('--metal-dark')); M.belt.color.set(css('--belt'))
    M.screen.color.set(plan); M.screen.opacity = dark ? 0.55 : 0.8
    M.paper.color.set(dark ? '#d9e1ee' : '#ffffff')
    M.plateSpec.color.set(dark ? '#f3f6fb' : '#f7f9fc'); M.platePlan.color.set(plan); M.plateCode.color.set(dark ? '#2a3448' : '#3b465c'); M.plateReport.color.set(pass)
    M.edge.color.set(plan); M.edgePass.color.set(pass)
    M.shadow.opacity = dark ? 0.55 : 0.16
    M.bpBg.color.set(css('--bp-bg')); M.bpGrid.color.set(css('--bp-ink')); M.bpGrid.opacity = 0.12
    M.bpGridMajor.color.set(css('--bp-ink')); M.bpGridMajor.opacity = 0.26
    M.bpLine.color.set(css('--bp-ink')); M.bpLine.opacity = 0.95; M.bpGate.color.set(gate)
    hemi.intensity = dark ? 1.15 : 1.4; key.intensity = dark ? 2.8 : 2.6
    rigs.forEach(r => r.lamps.forEach(l => { l.glow.material.color.set(l.kind === 'gate' ? gate : l.kind === 'pass' ? pass : plan) }))
    rigs.forEach(r => r.light?.color.set(gate))
    scene.fog = new THREE.Fog(new THREE.Color(css('--bg')), 24, 52)
    colors = { gate: new THREE.Color(gate), pass: new THREE.Color(pass), plan: new THREE.Color(plan), off: new THREE.Color(css('--lamp-off')) }
  }
  let dark = true
  let colors = { gate: new THREE.Color(), pass: new THREE.Color(), plan: new THREE.Color(), off: new THREE.Color() }
  setTheme()

  // ---------- DOM: station labels (name outside the lens, its yaml line inside) ----------
  labels.innerHTML = ST.map((s, i) => `<span class="fl${s.kind === 'gate' ? ' is-gate' : ''}" data-i="${i}"><b>${s.name}</b><code>${s.yaml}</code></span>`).join('')
  const labelEls = [...labels.querySelectorAll<HTMLElement>('.fl')]
  const tagTicket = document.createElement('span'); tagTicket.className = 'fl-ticket'; tagTicket.textContent = tickets[0].id; labels.appendChild(tagTicket)

  // ---------- framing ----------
  let w = 1, h = 1, portrait = false
  void portrait
  const look = new THREE.Vector3()
  const resize = () => {
    const r = host.getBoundingClientRect(); w = Math.max(1, r.width); h = Math.max(1, r.height)
    renderer.setSize(w, h, false); camera.aspect = w / h
    // portrait screens (phones, tablets upright) look down the line, whatever the stage's own shape
    portrait = innerWidth / innerHeight < 1
    if (portrait) {
      // phones: look down the line from its start, so it runs corner to corner
      const d = THREE.MathUtils.clamp(24 / camera.aspect, 25, 40)
      camera.fov = 36
      camera.position.set(-d * 0.62, d * 0.6, d * 0.38); look.set(3, -1.2, 0)
    } else {
      // landscape: a three-quarter view from the front, the line across the upper half
      const d = THREE.MathUtils.clamp(41 / Math.min(camera.aspect, 2.2), 18, 32)
      camera.fov = 28
      camera.position.set(d * 0.08, d * 1.08, d * 0.66); look.set(0.2, -5.0, -1.8)
    }
    camera.lookAt(look); camera.updateProjectionMatrix()
    lensBase = lensOverride ?? THREE.MathUtils.clamp(Math.min(w, h) * 0.17, 68, 200)
    if (!lensMoved) placeLensAtRest()
    if (stopped) render()
  }

  // ---------- lens state ----------
  let lensOverride: number | null = null
  let lensBase = 140, lensR = 0, lensTarget = 0, full = false, lensMoved = false
  const lensPos = new THREE.Vector2(w / 2, h / 2), lensAim = new THREE.Vector2(w / 2, h / 2)
  const v = new THREE.Vector3()
  const project = (x: number, y: number, z: number) => { v.set(x, y, z).applyMatrix4(world.matrixWorld).project(camera); return new THREE.Vector2((v.x * 0.5 + 0.5) * w, (-v.y * 0.5 + 0.5) * h) }
  const placeLensAtRest = () => { world.updateMatrixWorld(); const p = project(ST[7].x, 0.8, 0); lensAim.copy(p); if (!lensMoved) lensPos.copy(p) }
  const diag = () => Math.hypot(w, h)

  // pointer: the lens follows a mouse anywhere over the hero; touch drags it
  let tour = -1
  const onMove = (e: PointerEvent) => {
    const r = host.getBoundingClientRect()
    const x = e.clientX - r.left, y = e.clientY - r.top
    if (y < -40 || y > r.height + 40) return
    if (e.pointerType === 'mouse' || e.buttons) { lensAim.set(x, y); lensMoved = true; tour = -1; if (stopped) { lensPos.copy(lensAim); render() } }
  }
  const onLeave = () => { lensMoved = false; placeLensAtRest() }
  host.parentElement?.addEventListener('pointermove', onMove, { passive: true })
  host.parentElement?.addEventListener('pointerleave', onLeave)

  // ---------- simulation ----------
  let status = ''
  const emit = (t: T, st: St, holding: boolean) => {
    if (t !== tracked) return
    const human = holding && st.kind === 'gate'
    const k = ST.indexOf(st), next = ST[k + 1]
    const text = holding ? `${t.id} · ${st.say}${human ? ' · a person acts' : ''}` : next ? `${t.id} · on to ${next.name}` : `${t.id} · merged, off the line`
    if (text !== status) { status = text; opts.onStatus({ text, human, station: st.name }) }
  }
  const step = (dt: number, time: number) => {
    const order = [...tickets].sort((a, b) => b.x - a.x)
    order.forEach((t, idx) => {
      if (t.hold > 0) {
        t.hold -= dt
        if (t.hold <= 0) {
          const st = ST[t.at]; rigs[t.at].held = 0
          if (st.key in PLATE_AT) t.plates[PLATE_AT[st.key]].visible = true
          if (st.kind === 'verify') { t.pass = true; t.edge.material = M.edgePass }
          emit(t, st, false)
        }
        return
      }
      let nx = t.x + dt * SPEED
      const ahead = idx > 0 ? order[idx - 1] : null
      if (ahead && ahead.x - nx < GAP) nx = Math.max(t.x, ahead.x - GAP)
      for (let k = 0; k < ST.length; k++) {
        const s = ST[k]
        if (s.hold > 0 && !t.passed.has(k) && t.x < s.x && nx >= s.x) {
          nx = s.x; t.passed.add(k); t.hold = s.hold; t.at = k; rigs[k].held = time
          emit(t, s, true); break
        }
      }
      t.x = nx
      if (t.x > X1 + 0.2) {
        const last = Math.min(...tickets.map(o => o.x))
        reset(t, Math.min(X0, last - GAP * 1.6))
        t.id = `FACT-${Number(t.id.slice(5)) + N}`
        if (t === tracked) { status = `${t.id} · ${ST[0].say}`; opts.onStatus({ text: status, human: false, station: ST[0].name }) }
      }
    })
    // place tickets: a small drop out of the hopper, a lean onto the tray at the end
    tickets.forEach(t => {
      let y = 0, rz = 0
      if (t.x < ST[0].x + 0.4) y = Math.max(0, (ST[0].x + 0.4 - t.x)) * 0.9
      if (t.x > X1 - 0.3) { const k = (t.x - (X1 - 0.3)) / 0.5; y = -k * 0.3; rz = -k * 0.35 }
      t.g.position.set(t.x, y, 0); t.g.rotation.z = rz
      const fade = t.x < X0 + 0.6 ? 0 : 1
      t.g.visible = fade > 0 && t.x < X1 + 0.15
    })
    // rigs answer the tickets
    rigs.forEach((r, k) => {
      const holding = tickets.find(t => t.at === k && t.hold > 0)
      const p = holding ? 1 - holding.hold / r.st.hold : 0
      if (r.st.kind === 'gate') {
        const target = holding ? 0 : 1.25   // closed while a person is needed
        r.armA += (target - r.armA) * Math.min(1, dt * 7); if (r.arm) r.arm.rotation.x = -r.armA
        r.lamps[1].on += ((holding ? 1 : 0) - r.lamps[1].on) * Math.min(1, dt * 9)
        r.lamps[0].on = 1
        if (r.light) r.light.intensity = r.lamps[1].on * 7
      } else if (r.st.kind === 'press') {
        const down = holding ? Math.sin(Math.min(1, p * 1.3) * Math.PI) : 0
        r.pistonY += (down - r.pistonY) * Math.min(1, dt * 12); if (r.piston) r.piston.position.y = 1.7 - r.pistonY * 0.62
        r.lamps[0].on += ((holding ? 1 : 0) - r.lamps[0].on) * Math.min(1, dt * 8)
      } else if (r.st.kind === 'verify') {
        r.lamps.forEach((l, i) => { const on = holding ? (p > (i + 1) / 5 ? 1 : 0) : 0; l.on += (on - l.on) * Math.min(1, dt * 10) })
        if (r.beam) { const m = r.beam.material as THREE.MeshBasicMaterial; m.opacity = holding ? 0.75 : 0; r.beam.position.x = holding ? Math.sin(time * 6) * 0.34 : 0 }
      } else {
        r.lamps.forEach(l => { l.on += ((holding ? 1 : 0) - l.on) * Math.min(1, dt * 8) })
      }
      r.poolOn += ((holding ? 1 : 0) - r.poolOn) * Math.min(1, dt * 6)
      { const pm = r.pool.material as THREE.MeshBasicMaterial; const isGate = r.st.kind === 'gate'
        pm.color.copy(isGate && r.poolOn > 0.02 ? colors.gate : colors.plan); pm.opacity = (dark ? 0.16 : 0.07) + r.poolOn * (isGate ? 0.5 : 0.28) }
      r.lamps.forEach(l => {
        const c = l.kind === 'gate' ? colors.gate : l.kind === 'pass' ? colors.pass : colors.plan
        l.mat.color.copy(colors.off).lerp(c, Math.max(0.0, l.on))
        ;(l.glow.material as THREE.SpriteMaterial).opacity = l.on * (l.kind === 'gate' ? 0.85 : 0.65)
      })
    })
    slat.offset.x -= dt * SPEED / beltLen * slat.repeat.x
  }

  // ---------- drawing ----------
  const cur = { x: 0, y: 0 }, aim = { x: 0, y: 0 }
  const onTilt = (e: PointerEvent) => { if (e.pointerType !== 'mouse') return; aim.x = e.clientX / innerWidth - 0.5; aim.y = e.clientY / innerHeight - 0.5 }
  addEventListener('pointermove', onTilt, { passive: true })

  const drawDom = () => {
    // lens ring and its readout
    lensEl.style.setProperty('--lx', `${lensPos.x.toFixed(1)}px`)
    lensEl.style.setProperty('--ly', `${lensPos.y.toFixed(1)}px`)
    lensEl.style.setProperty('--lr', `${lensR.toFixed(1)}px`)
    lensEl.toggleAttribute('data-full', lensR > Math.max(w, h) * 0.75)
    let near = 0, best = Infinity
    const isFull = full || lensR > Math.max(w, h) * 0.75
    const pts = ST.map((s, i) => {
      const p = project(s.x, s.kind === 'press' ? 2.75 : s.kind === 'verify' ? 2.2 : 2.0, 0)
      // keep every label at least 16px inside the stage (labels are centred on x)
      const half = labelEls[i].offsetWidth / 2
      const x = Math.min(Math.max(p.x, half + 16), w - half - 16)
      labelEls[i].style.transform = `translate3d(${x.toFixed(1)}px, ${p.y.toFixed(1)}px, 0) translate(-50%, -100%)`
      const b = project(s.x, 0.6, 0).distanceTo(lensPos); if (b < best) { best = b; near = i }
      return p
    })
    // inside the lens only the nearest station speaks its yaml line; its neighbours step back
    ST.forEach((_, i) => {
      const inside = pts[i].distanceTo(lensPos) < lensR + 8 || project(ST[i].x, 0.6, 0).distanceTo(lensPos) < lensR
      const speak = isFull || (i === near && best < lensR)
      labelEls[i].toggleAttribute('data-lens', speak)
      labelEls[i].toggleAttribute('data-quiet', !speak && inside && !isFull)
      labelEls[i].toggleAttribute('data-row', isFull && i % 2 === 1)
    })
    tagEl.textContent = full || lensR > Math.max(w, h) * 0.75 ? 'stages/blueprint.yaml' : `stages/blueprint.yaml › ${ST[near].key}`
    const tk = tracked
    const tp = project(tk.x, 1.15, 0)
    tagTicket.style.transform = `translate3d(${tp.x.toFixed(1)}px, ${tp.y.toFixed(1)}px, 0) translate(-50%, -100%)`
    tagTicket.textContent = tk.id
    tagTicket.toggleAttribute('hidden', !tk.g.visible)
  }
  const render = () => {
    uLens.value.set(lensPos.x * dpr, (h - lensPos.y) * dpr, lensR * dpr)
    scene.updateMatrixWorld(); renderer.render(scene, camera); drawDom()
  }

  // ---------- the opening: the whole floor starts as its blueprint, then the lens closes to the pointer ----------
  let introT = opts.intro ? 0 : -1
  lensR = opts.intro ? diag() : 0
  lensTarget = lensBase
  setTimeout(() => { if (!opts.intro && !lensMoved) tour = opts.coarse ? 0 : -1 }, 0)

  resize()
  let rt = 0
  const ro = new ResizeObserver(() => { clearTimeout(rt); rt = window.setTimeout(resize, 120) }); ro.observe(host)
  document.fonts?.ready.then(() => { if (stopped) render() })

  let raf = 0, last = 0, visible = true, frames = 0, slow = 0
  const loop = (now: number) => {
    raf = requestAnimationFrame(loop)
    if (!visible || document.hidden) { last = now; return }
    const dt = last ? Math.min(0.05, (now - last) / 1000) : 0.016; last = now
    if (frames < 30) { frames++; slow += dt; if (frames === 30 && slow / 30 > 1 / 24) { cancelAnimationFrame(raf); stopped = true; lensR = lensTarget = full ? diag() : lensBase; render(); return } }
    const time = now / 1000
    step(dt, time)
    // opening: hold the blueprint for a beat, then close the lens (0.9s → 2.3s)
    if (introT >= 0) {
      introT += dt
      const k = ease((introT - 0.9) / 1.4)
      lensR = THREE.MathUtils.lerp(diag(), lensBase, k)
      if (introT > 2.3) { introT = -1; if (opts.coarse && !lensMoved) tour = 0 }
    } else {
      lensTarget = full ? diag() : lensBase
      lensR += (lensTarget - lensR) * Math.min(1, dt * 6)
    }
    // touch devices: the lens tours the line once, then rests on Verify
    if (tour >= 0 && !lensMoved) {
      tour += dt / 4.2
      const x = THREE.MathUtils.lerp(ST[0].x, ST[9].x, Math.min(1, tour))
      const p = tour < 1 ? project(x, 0.8, 0) : project(ST[7].x, 0.8, 0)
      lensAim.copy(p); if (tour > 1.4) tour = -1
    }
    lensPos.lerp(lensAim, Math.min(1, dt * 9))
    // touch: keep the whole lens on screen
    if (opts.coarse && !full) lensPos.set(THREE.MathUtils.clamp(lensPos.x, lensR + 12, w - lensR - 12), THREE.MathUtils.clamp(lensPos.y, lensR + 76, Math.max(lensR + 76, h - lensR - 12)))
    cur.x += (aim.x - cur.x) * 0.05; cur.y += (aim.y - cur.y) * 0.05
    world.rotation.y = cur.x * 0.05; world.rotation.x = cur.y * 0.025
    render()
  }
  const io = new IntersectionObserver(([e]) => { visible = e.isIntersecting }, { rootMargin: '80px' }); io.observe(host)

  // first frame
  step(0, 0)
  if (stopped) { lensR = lensBase; placeLensAtRest(); lensPos.copy(lensAim) }
  render()
  if (!stopped) raf = requestAnimationFrame(loop)
  { let k = 0; ST.forEach((s, i) => { if (s.x < tracked.x) k = i }); emit(tracked, ST[k], false) }

  return {
    setTheme: () => { setTheme(); render() },
    // film mode: pin the lens size (0 hides it), or null to return to the default
    setLensBase: (r: number | null) => { lensOverride = r; resize(); if (stopped) { lensR = full ? diag() : lensBase; render() } },
    setBlueprint: (on: boolean) => {
      full = on
      if (stopped) { lensR = on ? diag() : lensBase; render() }
    },
    dispose: () => {
      cancelAnimationFrame(raf); io.disconnect(); ro.disconnect(); clearTimeout(rt)
      host.parentElement?.removeEventListener('pointermove', onMove)
      host.parentElement?.removeEventListener('pointerleave', onLeave)
      removeEventListener('pointermove', onTilt)
      scene.traverse(o => { const m = o as THREE.Mesh; m.geometry?.dispose?.() })
      Object.values(M).forEach(m => m.dispose()); lampMats.forEach(m => m.dispose())
      glowTex.dispose(); slat.dispose()
      renderer.dispose(); renderer.domElement.remove(); labels.innerHTML = ''
    },
  }
}
