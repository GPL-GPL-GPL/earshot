// Vite config for the Earshot webviews (docs/design/shell.md §5).
// `npm run dev:web` serves the pages in a plain browser: /pill/ is the real
// W0 surface; /hud/ and /onboarding/ are stubs until W3/W4. MPA mode so a
// missing page 404s honestly instead of falling back to an SPA index.
import { defineConfig } from 'vite';
import { fileURLToPath } from 'node:url';

const page = (rel: string): string => fileURLToPath(new URL(rel, import.meta.url));

export default defineConfig({
  root: 'src',
  base: './',
  appType: 'mpa',
  server: {
    port: 5183,
    strictPort: true, // tauri devUrl points here — silent port drift would blank the pill
  },
  preview: {
    port: 5183,
  },
  build: {
    outDir: '../dist',
    emptyOutDir: true,
    rollupOptions: {
      input: {
        index: page('src/index.html'),
        pill: page('src/pill/index.html'),
        hud: page('src/hud/index.html'),
        onboarding: page('src/onboarding/index.html'),
      },
    },
  },
});
