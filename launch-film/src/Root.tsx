import { Composition } from 'remotion'
import { Film } from './Film'
import { FILM_FRAMES, FPS } from './timeline'

export const Root: React.FC = () => (
  <Composition id="LaunchFilm" component={Film} durationInFrames={FILM_FRAMES} fps={FPS} width={1920} height={1080}
    defaultProps={{ bgm: true }} />
)
