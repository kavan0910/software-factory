// Signature effect "exploded view" (signature-effects.md #4): the seven layers of the
// factory as stacked plates. Scroll progress p (0..1) separates them, staggered, and turns
// the stack from face-on to a 3/4 view; each label is joined to its plate by a leader
// line projected from 3D. Renders only when progress changes.
import * as THREE from 'three'

function css(name: string) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || '#888' }
const ease = (t: number) => 1 - Math.pow(1 - Math.min(1, Math.max(0, t)), 3)

export type Exploded = { setProgress: (p: number) => void; setTheme: () => void; dispose: () => void }

// what each layer actually holds, drawn on its top face (layer 00 at the bottom)
const ARTEFACTS: { kind: 'text' | 'graph' | 'bars'; lines?: string[] }[] = [
  { kind: 'text', lines: ['factory.yaml', 'agents: 8', 'stages: blueprint', 'gates: 3 people'] },
  { kind: 'text', lines: ['runs/FACT-12/', 'transcript.jsonl', 'plan.json', 'lessons.sqlite'] },
  { kind: 'text', lines: ['sandbox FACT-12', 'egress: allowlist', 'secrets: none', 'cpu 2  ram 4g'] },
  { kind: 'text', lines: ['models by stage', 'build   opus-5.5', 'verify  sonnet-5.5', 'score   haiku-5.5'] },
  { kind: 'bars' },
  { kind: 'graph' },
  { kind: 'text', lines: ['jira: every 3 min', 'gh pr create', 'factory start', 'factory steer'] },
]
function artefactTexture(i: number) {
  const c = document.createElement('canvas'); c.width = 840; c.height = 560
  const g = c.getContext('2d')!
  const plan = css('--plan'), gate = css('--gate'), ink = css('--text-1'), muted = css('--text-2')
  const a = ARTEFACTS[i]
  g.font = '500 46px "Geist Mono", ui-monospace, monospace'; g.textBaseline = 'top'
  // draw toward the plate's front edge (canvas bottom): that strip stays visible under the plate above
  g.translate(0, a.kind === 'bars' ? 60 : a.kind === 'graph' ? 130 : 120)
  if (a.kind === 'text') {
    a.lines!.forEach((l, k) => { g.fillStyle = k === 0 ? ink : muted; g.fillText(l, 64, 80 + k * 80) })
  } else if (a.kind === 'bars') {
    g.fillStyle = ink; g.fillText('scorers  pass rate', 64, 80)
    ;[0.92, 0.84, 0.97, 0.71, 0.88, 0.93].forEach((v, k) => {
      g.fillStyle = muted; g.globalAlpha = 0.35; g.fillRect(64, 160 + k * 58, 640, 26)
      g.globalAlpha = 1; g.fillStyle = plan; g.fillRect(64, 160 + k * 58, 640 * v, 26)
    })
  } else {
    g.fillStyle = ink; g.fillText('blueprint.yaml', 64, 80)
    g.strokeStyle = plan; g.lineWidth = 6; g.beginPath(); g.moveTo(110, 330); g.lineTo(760, 330); g.stroke()
    ;[110, 240, 370, 500, 630, 760].forEach((x, k) => {
      const human = k === 2 || k === 5
      g.beginPath(); g.arc(x, 330, 26, 0, Math.PI * 2); g.fillStyle = css('--surface'); g.fill()
      g.lineWidth = 7; g.strokeStyle = human ? gate : plan; g.stroke()
    })
  }
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4
  return t
}

export function mountExploded(host: HTMLElement, svg: SVGSVGElement, labels: HTMLElement[]): Exploded | null {
  const probe = document.createElement('canvas')
  if (!(probe.getContext('webgl2') || probe.getContext('webgl'))) return null
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true })
  renderer.setPixelRatio(Math.min(devicePixelRatio, 1.75))
  renderer.outputColorSpace = THREE.SRGBColorSpace
  host.appendChild(renderer.domElement)
  renderer.domElement.setAttribute('aria-hidden', 'true')

  const scene = new THREE.Scene()
  const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 100)
  const stack = new THREE.Group(); scene.add(stack)
  scene.add(new THREE.AmbientLight(0xffffff, 1.4))
  const sun = new THREE.DirectionalLight(0xffffff, 1.8); sun.position.set(3, 8, 5); scene.add(sun)

  const N = labels.length
  const geo = new THREE.BoxGeometry(4.2, 0.14, 2.8)
  const edgeGeo = new THREE.EdgesGeometry(geo)
  const plateMat = new THREE.MeshStandardMaterial({ roughness: 0.6, metalness: 0.05, transparent: true, opacity: 0.92 })
  const edgeMat = new THREE.LineBasicMaterial({ transparent: true, opacity: 0.9 })
  const gridMat = new THREE.LineBasicMaterial({ transparent: true, opacity: 0.25 })
  // a faint ruled grid on each plate: the blueprint, layer by layer
  const gpts: number[] = []
  for (let x = -2.1; x <= 2.1 + 1e-6; x += 0.35) gpts.push(x, 0.071, -1.4, x, 0.071, 1.4)
  for (let z = -1.4; z <= 1.4 + 1e-6; z += 0.35) gpts.push(-2.1, 0.071, z, 2.1, 0.071, z)
  const gridGeo = new THREE.BufferGeometry(); gridGeo.setAttribute('position', new THREE.Float32BufferAttribute(gpts, 3))
  const faceGeo = new THREE.PlaneGeometry(4.2, 2.8)
  const faceMats: THREE.MeshBasicMaterial[] = []
  const plates = Array.from({ length: N }, (_, i) => {
    const g = new THREE.Group()
    const fm = new THREE.MeshBasicMaterial({ transparent: true, depthWrite: false }); faceMats.push(fm)
    const face = new THREE.Mesh(faceGeo, fm); face.rotation.x = -Math.PI / 2; face.position.y = 0.072
    g.add(new THREE.Mesh(geo, plateMat), new THREE.LineSegments(edgeGeo, edgeMat), new THREE.LineSegments(gridGeo, gridMat), face)
    stack.add(g); return g
  })
  const paint = () => faceMats.forEach((m, i) => { m.map?.dispose(); m.map = artefactTexture(i); m.needsUpdate = true })

  const setTheme = () => {
    const dark = document.documentElement.dataset.theme !== 'light'
    plateMat.color.set(dark ? '#16213a' : '#ffffff')
    edgeMat.color.set(css('--plan')); gridMat.color.set(css('--plan')); gridMat.opacity = dark ? 0.22 : 0.18
    svg.style.color = css('--text-3')
    paint()
  }
  setTheme()
  document.fonts?.ready.then(() => { paint(); render() })

  let w = 1, h = 1, p = 0
  const resize = () => {
    const r = host.getBoundingClientRect(); w = Math.max(1, r.width); h = Math.max(1, r.height)
    renderer.setSize(w, h, false); camera.aspect = w / h; camera.updateProjectionMatrix()
    svg.setAttribute('viewBox', `0 0 ${w} ${h}`); render()
  }
  const v = new THREE.Vector3()
  const render = () => {
    const spread = 1.4
    plates.forEach((g, i) => {
      // bottom layer (00) stays; each one above lifts a little later
      const join = 1
      const k = ease((p - i * 0.035) / 0.5) * join
      g.position.y = i * 0.18 + i * spread * k
    })
    // the spotlight walks 00 → 06 between 30% and 90%; after that the whole stack is lit again
    const active = p < 0.3 || p > 0.9 ? -1 : Math.min(N - 1, Math.floor(((p - 0.3) / 0.6) * N))
    faceMats.forEach((m, i) => { m.opacity = active < 0 || i === active ? 1 : 0.28 })
    labels.forEach((l, i) => l.toggleAttribute('data-active', i === active))
    // the spotlit plate slides out toward you so its artefact can be read
    plates.forEach((g, i) => { const u = p < 0.3 || p > 0.9 ? 9 : ((p - 0.3) / 0.6) * N - i - 0.5; const t = ease(Math.max(0, 1 - Math.abs(u) * 1.4) * 1.6); g.position.x = -0.8 * t; g.rotation.x = 0.3 * t; g.scale.setScalar(1 + 0.1 * t); if (p >= 0.3 && p <= 0.9) g.position.y += 0.85 * Math.max(-1, Math.min(1, -u)) })
    const turn = ease(p / 0.8)
    stack.rotation.set(0.08 + turn * 0.42, -0.2 - turn * 0.55, 0)
    const joinTop = 1
    const top = (N - 1) * (0.18 + 1.4 * ease((p - (N - 1) * 0.035) / 0.5) * joinTop)
    stack.position.set(-1.1, -top / 2 + 0.3, 0)
    camera.position.set(0, 1.2, 27); camera.lookAt(0, 0, 0)
    scene.updateMatrixWorld(); renderer.render(scene, camera)
    // leaders: from each plate's right edge to its label's left edge
    const hr = host.getBoundingClientRect()
    const lines: string[] = []
    plates.forEach((g, i) => {
      let x1 = -1e9, y1 = 0
      for (const z of [-1.4, -0.7, 0, 0.7, 1.4]) {
        v.set(2.1, 0.07, z).applyMatrix4(g.matrixWorld).project(camera)
        const sx = (v.x * 0.5 + 0.5) * w; if (sx > x1) { x1 = sx; y1 = (-v.y * 0.5 + 0.5) * h }
      }
      const lr = labels[i].getBoundingClientRect()
      const x2 = lr.left - hr.left - 10, y2 = lr.top - hr.top + 11
      const on = Math.max(0.35, ease((p - i * 0.035 - 0.2) / 0.25))
      labels[i].toggleAttribute('data-on', on > 0.5 && p > 0.02)
      if (on > 0.02) lines.push(`<path d="M${x1.toFixed(1)} ${y1.toFixed(1)} L${(x2 - 24).toFixed(1)} ${y2.toFixed(1)} L${x2.toFixed(1)} ${y2.toFixed(1)}" fill="none" stroke="currentColor" stroke-width="1" opacity="${on.toFixed(2)}"/><circle cx="${x1.toFixed(1)}" cy="${y1.toFixed(1)}" r="2.5" fill="currentColor" opacity="${on.toFixed(2)}"/>`)
    })
    svg.innerHTML = lines.join('')
  }
  resize()
  const ro = new ResizeObserver(resize); ro.observe(host)

  return {
    setProgress: (np: number) => { if (Math.abs(np - p) < 0.0005) return; p = np; render() },
    setTheme: () => { setTheme(); render() },
    dispose: () => {
      ro.disconnect(); faceGeo.dispose(); faceMats.forEach(m => { m.map?.dispose(); m.dispose() }); geo.dispose(); edgeGeo.dispose(); gridGeo.dispose(); plateMat.dispose(); edgeMat.dispose(); gridMat.dispose()
      renderer.dispose(); renderer.domElement.remove(); svg.innerHTML = ''
    },
  }
}
