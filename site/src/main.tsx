import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import '@fontsource-variable/geist'
import '@fontsource-variable/geist-mono'
import './styles.css'
import '../../factory/console-web/src/shell.css'

document.documentElement.classList.add('js')
// film mode for the product video: ?film=floor hides the page chrome over the hero
const film = new URLSearchParams(location.search).get('film')
if (film) document.documentElement.classList.add('film', 'film-' + film)
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
