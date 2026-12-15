// Page motion: Lenis smooth scroll on GSAP's clock, SplitText headline reveals on scroll,
// a magnetic primary CTA, cursor-lit surfaces and count-up stats. Nothing here runs under
// prefers-reduced-motion; every element's resting state is its finished state.
import gsap from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'
import { SplitText } from 'gsap/SplitText'
import Lenis from 'lenis'
import 'lenis/dist/lenis.css'

gsap.registerPlugin(ScrollTrigger, SplitText)

export function startMotion(): () => void {
  const calm = matchMedia('(prefers-reduced-motion: reduce)').matches
  const cleanups: (() => void)[] = []
  if (calm) return () => {}

  // smooth scroll, one clock with GSAP (libraries.md)
  const lenis = new Lenis({ autoRaf: false, anchors: { offset: matchMedia('(max-width: 860px)').matches ? 0 : matchMedia('(max-width: 1180px)').matches ? -101 : -113 } })
  lenis.on('scroll', ScrollTrigger.update)
  const tick = (t: number) => lenis.raf(t * 1000)
  gsap.ticker.add(tick); gsap.ticker.lagSmoothing(0)
  ;(window as unknown as { __lenis?: Lenis }).__lenis = lenis
  cleanups.push(() => { gsap.ticker.remove(tick); lenis.destroy() })

  const ctx = gsap.context(() => {
    // section headlines rise word by word out of a mask, once, then revert to plain text
    document.querySelectorAll<HTMLElement>('main h2').forEach(h => {
      const split = SplitText.create(h, { type: 'words', mask: 'words', aria: 'auto' })
      gsap.set(split.words, { willChange: 'transform', force3D: true })
      gsap.from(split.words, {
        yPercent: 110, duration: 0.9, ease: 'expo.out', stagger: 0.035,
        scrollTrigger: { trigger: h, start: 'top 85%', once: true },
        onComplete: () => split.revert(),
      })
    })
    // count-up stats
    document.querySelectorAll<HTMLElement>('[data-count]').forEach(el => {
      const to = Number(el.dataset.count), pre = el.dataset.prefix ?? ''
      const o = { v: 0 }
      gsap.to(o, { v: to, duration: 1.2, ease: 'power3.out', scrollTrigger: { trigger: el, start: 'top 92%', once: true },
        onUpdate: () => { el.textContent = pre + Math.round(o.v) } })
    })
    // depth on the console as it scrolls in
    const shot = document.querySelector('.console-shot')
    if (shot) gsap.fromTo(shot, { rotateX: 12, y: 70 }, { rotateX: 0, y: 0, ease: 'none', scrollTrigger: { trigger: shot, start: 'top 95%', end: 'top 45%', scrub: true } })
  })
  cleanups.push(() => ctx.revert())

  // magnetic primary CTA and cursor-lit surfaces: hover-capable pointers only
  if (matchMedia('(hover: hover) and (pointer: fine)').matches) {
    document.querySelectorAll<HTMLElement>('.magnetic').forEach(b => {
      const xTo = gsap.quickTo(b, 'x', { duration: 0.5, ease: 'power3.out' })
      const yTo = gsap.quickTo(b, 'y', { duration: 0.5, ease: 'power3.out' })
      const move = (e: PointerEvent) => { const r = b.getBoundingClientRect(); const c = (v: number) => Math.max(-6, Math.min(6, v)); xTo(Math.max(-3, Math.min(3, (e.clientX - r.left - r.width / 2) * 0.08))); yTo(c((e.clientY - r.top - r.height / 2) * 0.2)) }
      const leave = () => { xTo(0); yTo(0) }
      b.addEventListener('pointermove', move); b.addEventListener('pointerleave', leave)
      cleanups.push(() => { b.removeEventListener('pointermove', move); b.removeEventListener('pointerleave', leave) })
    })
    const lit = (e: PointerEvent) => {
      const el = (e.target as Element)?.closest?.<HTMLElement>('.lit'); if (!el) return
      const r = el.getBoundingClientRect(); el.style.setProperty('--mx', `${e.clientX - r.left}px`); el.style.setProperty('--my', `${e.clientY - r.top}px`)
    }
    document.addEventListener('pointermove', lit, { passive: true })
    cleanups.push(() => document.removeEventListener('pointermove', lit))
  }
  return () => cleanups.forEach(c => c())
}
