import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vite';

// Keep the frontend under /svelte while the Python API runs separately.
const backend = process.env.PROMPTSTRIKE_API_ORIGIN || 'http://127.0.0.1:8000';

export default defineConfig({
  plugins: [
    sveltekit({
      paths: { base: '/svelte' },
      adapter: adapter({
        pages: 'build',
        assets: 'build',
        fallback: 'index.html'
      }),
      prerender: { entries: [] }
    })
  ],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': backend,
      '/openapi.json': backend,
      '/docs': backend
    }
  }
});
