import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import './styles.css'

document.documentElement.classList.add('js')
// film mode for the product video: ?film=floor hides the page chrome over the hero
const film = new URLSearchParams(location.search).get('film')
if (film) document.documentElement.classList.add('film', 'film-' + film)
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
