// The hero's atmosphere: a fragment shader (WebGL through OGL) that flows warm light across the top of the page and bends
// toward the cursor. One hue (the page's orange, which only means "a person acts" elsewhere, so it stays faint and soft).
// It draws at a quarter of the pixels (the shader is smooth, the canvas is scaled up), pauses off screen and in a hidden
// tab, draws a single still under reduced motion, and leaves the CSS glow underneath when WebGL is not there.
import { useEffect, useRef } from 'react'
import { Renderer, Program, Mesh, Triangle } from 'ogl'

const VERT = `attribute vec2 position; attribute vec2 uv; varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position, 0.0, 1.0); }`
const FRAG = `precision highp float; varying vec2 vUv;
uniform float uTime; uniform vec2 uRes; uniform vec2 uMouse; uniform float uDark;
float hash(vec2 p){ p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
float noise(vec2 p){ vec2 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash(i), hash(i + vec2(1,0)), f.x), mix(hash(i + vec2(0,1)), hash(i + vec2(1,1)), f.x), f.y); }
float fbm(vec2 p){ float v = 0.0, a = 0.5; for (int i = 0; i < 5; i++){ v += a * noise(p); p = p * 2.02 + 7.3; a *= 0.5; } return v; }
void main(){
  vec2 asp = vec2(uRes.x / uRes.y, 1.0);
  vec2 p = (vUv - 0.5) * asp * 1.7;
  vec2 m = (uMouse - 0.5) * asp * 1.7;
  float t = uTime * 0.11;
  vec2 q = vec2(fbm(p + t), fbm(p + vec2(5.2, 1.3) - t));
  float f = fbm(p + q * 1.8 + m * 0.35 + t * 0.6);
  float core = smoothstep(1.35, 0.0, length(p - vec2(0.1, 0.42) - m * 0.5));
  float body = smoothstep(0.24, 0.8, f) * core;
  vec3 warm = mix(vec3(1.0, 0.50, 0.20), vec3(1.0, 0.74, 0.50), f);
  vec3 deep = mix(vec3(0.86, 0.34, 0.10), vec3(0.55, 0.20, 0.06), f);
  vec3 col = mix(warm, deep, uDark);
  float a = body * mix(0.8, 0.55, uDark);
  float fade = smoothstep(0.0, 0.5, vUv.y);
  a *= fade;
  gl_FragColor = vec4(col * a, a);
}`

function ok(): boolean {
  const nav = navigator as Navigator & { connection?: { saveData?: boolean } }
  if (nav.connection?.saveData) return false
  try { const c = document.createElement('canvas'); return !!(c.getContext('webgl2') || c.getContext('webgl')) } catch { return false }
}

export default function Aurora() {
  const host = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const el = host.current
    if (!el || !ok()) return
    const still = matchMedia('(prefers-reduced-motion: reduce)').matches
    const renderer = new Renderer({ alpha: true, premultipliedAlpha: true, antialias: false, dpr: 0.5 })
    const gl = renderer.gl
    gl.clearColor(0, 0, 0, 0)
    el.appendChild(gl.canvas)
    const program = new Program(gl, {
      vertex: VERT, fragment: FRAG, transparent: true,
      uniforms: { uTime: { value: 0 }, uRes: { value: [1, 1] }, uMouse: { value: [0.55, 0.6] }, uDark: { value: 0 } },
    })
    const mesh = new Mesh(gl, { geometry: new Triangle(gl), program })
    const size = () => { renderer.setSize(el.clientWidth, el.clientHeight); program.uniforms.uRes.value = [gl.drawingBufferWidth, gl.drawingBufferHeight] }
    size()
    const ro = new ResizeObserver(size); ro.observe(el)
    const mouse = [0.55, 0.6], target = [0.55, 0.6]
    const onMove = (e: PointerEvent) => { target[0] = e.clientX / innerWidth; target[1] = 1 - e.clientY / innerHeight }
    if (!still && matchMedia('(hover: hover)').matches) addEventListener('pointermove', onMove, { passive: true })
    const theme = () => { program.uniforms.uDark.value = document.documentElement.dataset.theme === 'dark' ? 1 : 0; draw(performance.now()) }
    const mo = new MutationObserver(theme); mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
    let raf = 0, visible = true, t0 = performance.now(), last = t0
    const draw = (now: number) => {
      const dt = Math.min(0.05, (now - last) / 1000); last = now
      mouse[0] += (target[0] - mouse[0]) * (1 - Math.exp(-dt * 2.2)); mouse[1] += (target[1] - mouse[1]) * (1 - Math.exp(-dt * 2.2))
      program.uniforms.uMouse.value = mouse
      program.uniforms.uTime.value = still ? 3 : (now - t0) / 1000
      renderer.render({ scene: mesh })
    }
    const frame = (now: number) => { draw(now); raf = requestAnimationFrame(frame) }
    const sync = () => { cancelAnimationFrame(raf); if (visible && !document.hidden && !still) { last = performance.now(); raf = requestAnimationFrame(frame) } }
    const io = new IntersectionObserver(([e]) => { visible = e.isIntersecting; sync() }, { threshold: 0 })
    io.observe(el)
    document.addEventListener('visibilitychange', sync)
    program.uniforms.uDark.value = document.documentElement.dataset.theme === 'dark' ? 1 : 0
    draw(performance.now()); sync()
    el.parentElement?.setAttribute('data-gl', '')
    return () => {
      cancelAnimationFrame(raf); io.disconnect(); ro.disconnect(); mo.disconnect()
      document.removeEventListener('visibilitychange', sync); removeEventListener('pointermove', onMove)
      el.parentElement?.removeAttribute('data-gl')
      gl.getExtension('WEBGL_lose_context')?.loseContext(); gl.canvas.remove()
    }
  }, [])
  return <div className="shader" ref={host} aria-hidden="true" />
}
