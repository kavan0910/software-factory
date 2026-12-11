import { Composition } from 'remotion'
import { Film } from './Film'
import { FILM_FRAMES } from './timeline'

export const Root = () => (
  <Composition id="FactoryFilm" component={Film} durationInFrames={FILM_FRAMES} fps={30} width={1920} height={1080} defaultProps={{ bgm: true }} />
)
