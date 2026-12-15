import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// The landing page is served by the factory's own server at /, beside the console at /console/ (one app, one
// port). Built into the Python package like the console, so `factory console` serves both straight after a clone.
export default defineConfig({
  plugins: [react()],
  base: './',
  build: { outDir: '../factory/src/swfactory/console/site', emptyOutDir: true },
})
