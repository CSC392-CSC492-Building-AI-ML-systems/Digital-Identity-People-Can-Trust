import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import path from 'node:path';
import { readFile, readdir } from 'node:fs/promises';

const datasetDirectory = path.resolve(import.meta.dirname, '../dataset_tools/output/dataset');
const outputDirectory = path.resolve(import.meta.dirname, '../dataset_tools/output');

export default defineConfig({
  plugins: [react(), tailwindcss(), {
    name: 'local-mines-dataset',
    configureServer(server) {
      // Dev-only access to synthetic replay artifacts. No arbitrary filesystem paths.
      server.middlewares.use('/__mines-dataset', async (request, response) => {
        const url = new URL(request.url ?? '/', 'http://localhost');
        const route = url.pathname;
        const selected = url.searchParams.get('dataset') ?? 'dataset';
        if (!/^[a-zA-Z0-9_-]+$/.test(selected)) { response.statusCode = 400; response.end('Invalid dataset name'); return; }
        const directory = selected === 'dataset' ? datasetDirectory : path.join(outputDirectory, selected);
        if (route === '/datasets' && request.method === 'GET') {
          const datasets = [];
          for (const entry of await readdir(outputDirectory, { withFileTypes: true })) {
            if (!entry.isDirectory() || !/^[a-zA-Z0-9_-]+$/.test(entry.name)) continue;
            try {
              const manifest = JSON.parse(await readFile(path.join(outputDirectory, entry.name, 'manifest.json'), 'utf8'));
              datasets.push({ name: entry.name, complete: manifest.complete, sessions: manifest.counts?.sessions ?? 0,
                planned_sessions: manifest.planned_sessions ?? manifest.counts?.sessions ?? 0 });
            } catch { /* A capture may be initializing. */ }
          }
          response.setHeader('Content-Type', 'application/json'); response.setHeader('Cache-Control', 'no-store');
          response.end(JSON.stringify(datasets)); return;
        }
        const match = /^\/(samples|actions|labels)\/([a-zA-Z0-9_-]+)$/.exec(route);
        const filename = route === '/sessions' ? 'sessions.jsonl' : match
          ? `${match[1]}/${match[2]}.jsonl${match[1] === 'samples' ? '.gz' : ''}` : null;
        if (request.method !== 'GET' || !filename) { response.statusCode = 404; response.end(); return; }
        try {
          const contents = await readFile(path.join(directory, filename));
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
