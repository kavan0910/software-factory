import { useEffect, useRef, useState } from 'react'
import { AnimatePresence, LayoutGroup, MotionConfig, motion } from 'motion/react'
import { Mark } from '../header'
import Roll from './Roll'
import { useAuth } from '../auth'
import { Icon } from '../ui'
import type { Theme } from '../theme'

type Item = { href: string; label: string }

/** The landing page's own header: the product, where you are on the page, and the way in. It knows nothing about the
    app's pages: those live behind sign-in, under the console's own header. */
export default function SiteHeader({ nav, current, theme, setTheme }: { nav: Item[]; current: string; theme: Theme; setTheme: (t: Theme) => void }) {
  const { me, user } = useAuth()
  // Until the server has answered, show no account buttons rather than the wrong ones.
  const accounts = !!me && me.auth_required
  // phones and tablets: the section links live behind a menu button
  const [menu, setMenu] = useState(false)
  const bar = useRef<HTMLElement>(null)
  const btn = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (!menu) return
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') { setMenu(false); btn.current?.focus() } }
    const out = (e: PointerEvent) => { if (!bar.current?.contains(e.target as Node)) setMenu(false) }
    const wide = matchMedia('(min-width: 1181px)')
    const close = () => setMenu(false)
    document.addEventListener('keydown', key); document.addEventListener('pointerdown', out); wide.addEventListener('change', close)
    return () => { document.removeEventListener('keydown', key); document.removeEventListener('pointerdown', out); wide.removeEventListener('change', close) }
  }, [menu])
  return (
    <MotionConfig reducedMotion="user">
    <header className="top" data-shell ref={bar}>
      <div className="top-in">
        <a className="brand" href="/" aria-label="Software Factory, home">
          <Mark />
          <span className="word">Software Factory</span>
        </a>
        <nav className="nav" aria-label="On this page">
          <LayoutGroup id="site-nav">
            {nav.map((n) => {
              const on = current === n.href.slice(1)
              return (
                <a key={n.href} href={n.href} aria-current={on ? 'location' : undefined}>
                  {on && <motion.span layoutId="nav-pill" className="nav-pill" transition={{ type: 'spring', stiffness: 420, damping: 36, mass: 0.8 }} />}
                  <span className="lbl">{n.label}</span>
                </a>
              )
            })}
          </LayoutGroup>
        </nav>
        <div className="top-right">
          <div className="seg" role="group" aria-label="Theme">
            {([['light', 'sun', 'Day'], ['dark', 'moon', 'Night'], ['auto', 'auto', 'System']] as const).map(([t, icon, name]) => (
              <button key={t} type="button" aria-pressed={theme === t} onClick={() => setTheme(t)} aria-label={`${name} theme`} title={`${name} theme`}>
                <Icon name={icon} size={14} />
                <span>{name}</span>
              </button>
            ))}
          </div>
          {user ? (
            <>
              <span className="top-who" role="img" aria-label={`Signed in as ${user.name || user.email}`} title={`Signed in as ${user.name || user.email}`}>{(user.name || user.email).trim()[0]?.toUpperCase()}</span>
              <a className="btn btn-sm btn-primary" href="/console/"><Roll>Open console</Roll></a>
            </>
          ) : accounts ? (
            <>
              <a className="top-link" href="/console/">Sign in</a>
              <a className="btn btn-sm btn-primary" href="/console/#/join" title="Sign up with an invite code"><Roll>Sign up</Roll></a>
            </>
          ) : me ? (
            <a className="btn btn-sm btn-primary" href="/console/"><Roll>Open console</Roll></a>
          ) : null}
          <button ref={btn} type="button" className="menu-btn" aria-expanded={menu} aria-controls="site-menu" aria-label={menu ? 'Close menu' : 'Open menu'} onClick={() => setMenu(!menu)}><i /><i /></button>
        </div>
      </div>
      <AnimatePresence>
        {menu && (
          <motion.nav id="site-menu" className="menu" aria-label="Sections" initial={{ opacity: 0, y: -10, scale: 0.97 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: -8, scale: 0.98 }} transition={{ duration: 0.24, ease: [0.22, 1, 0.36, 1] }}>
            {nav.map((n) => <a key={n.href} href={n.href} aria-current={current === n.href.slice(1) ? 'location' : undefined} onClick={() => setMenu(false)}>{n.label}</a>)}
          </motion.nav>
        )}
      </AnimatePresence>
    </header>
    </MotionConfig>
  )
}
