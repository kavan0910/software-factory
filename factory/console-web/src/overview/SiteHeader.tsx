import { Mark } from '../header'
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
  return (
    <header className="top" data-shell>
      <div className="top-in">
        <a className="brand" href="/" aria-label="Software Factory, home">
          <Mark />
          <span className="word">Software Factory</span>
        </a>
        <nav className="nav" aria-label="On this page">
          {nav.map((n) => (
            <a key={n.href} href={n.href} aria-current={current === n.href.slice(1) ? 'location' : undefined}>{n.label}</a>
          ))}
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
              <span className="top-who" title={user.email}>{user.name || user.email}</span>
              <a className="btn btn-sm btn-primary" href="/console/">Open console</a>
            </>
          ) : accounts ? (
            <>
              <a className="btn btn-sm" href="/console/">Sign in</a>
              <a className="btn btn-sm btn-primary" href="/console/#/join" title="Sign up with an invite code">Sign up</a>
            </>
          ) : me ? (
            <a className="btn btn-sm btn-primary" href="/console/">Open console</a>
          ) : null}
        </div>
      </div>
    </header>
  )
}
