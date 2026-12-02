import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import path from 'node:path';
import { readFile } from 'node:fs/promises';

const datasetDirectory = path.resolve(import.meta.dirname, '../dataset_tools/output/dataset');

export default defineConfig({
  plugins: [react(), tailwindcss(), {
    name: 'local-mines-dataset',
    configureServer(server) {
      // Dev-only access to synthetic replay artifacts. No arbitrary filesystem paths.
      server.middlewares.use('/__mines-dataset', async (request, response) => {
        const route = (request.url ?? '').split('?')[0];
        const match = /^\/(samples|actions|labels)\/([a-zA-Z0-9_-]+)$/.exec(route);
        const filename = route === '/sessions' ? 'sessions.jsonl' : match
          ? `${match[1]}/${match[2]}.jsonl${match[1] === 'samples' ? '.gz' : ''}` : null;
        if (request.method !== 'GET' || !filename) { response.statusCode = 404; response.end(); return; }
        try {
          const contents = await readFile(path.join(datasetDirectory, filename));
          response.setHeader('Content-Type', 'application/x-ndjson; charset=utf-8');
          response.setHeader('Cache-Control', 'no-store');
          if (filename.endsWith('.gz')) response.setHeader('Content-Encoding', 'gzip');
          response.end(contents);
        } catch {
          response.statusCode = 404;
          response.end('Dataset file not found. Generate the Mines dataset or choose local files.');
        }
      });
    },
  }],
  server: {
    host: '0.0.0.0',
    proxy: { '/api': 'http://127.0.0.1:5432' },
  },
  resolve: {
    alias: {
      '@': path.resolve(import.meta.dirname, 'src'),
    },
  },
});
