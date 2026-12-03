import { readFile } from 'node:fs/promises';
import { resolve, join } from 'node:path';

try {
  const directory = resolve(process.argv[2] ?? 'output/dataset-longitudinal');
  const manifest = JSON.parse(await readFile(join(directory, 'manifest.json'), 'utf8'));
  console.log(`Dataset: ${directory}`);
  console.log(`Status: ${manifest.status ?? (manifest.complete ? 'complete' : 'recording')}`);
  console.log(`Sessions: ${manifest.counts.sessions} / ${manifest.planned_sessions ?? manifest.counts.sessions}`);
  if (manifest.planned_rounds) console.log(`Rounds: ${manifest.counts.rounds} / ${manifest.planned_rounds}`);
  console.log(`Cursor samples: ${manifest.counts.samples.toLocaleString()}`);
  if (manifest.last_error) console.log(`Last error: ${manifest.last_error}`);
} catch (error) { console.error(error.message); process.exitCode = 1; }
