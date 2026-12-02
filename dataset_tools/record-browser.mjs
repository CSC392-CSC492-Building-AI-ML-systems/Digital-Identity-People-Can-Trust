import { access, mkdir, writeFile, appendFile } from 'node:fs/promises';
import { resolve, join } from 'node:path';
import { gzipSync } from 'node:zlib';
import { fileURLToPath } from 'node:url';
import puppeteer from 'puppeteer-core';
import { parseArgs } from './generate.mjs';
import { buildPersonas, createRng } from './personas.mjs';
import { baselineProfiles, sessionMetrics } from './metrics.mjs';
import { recordSession } from './browser-recorder.mjs';

const jsonl = (rows) => rows.map((row) => JSON.stringify(row)).join('\n') + '\n';

export function cohortPlan(personas, seed) {
  const rng = createRng(`${seed}:cohort-scenarios`), plan = new Map();
  for (const group of ['under_19', '19_plus']) {
    const kinds = [...Array(25).fill('none'), ...Array(group === 'under_19' ? 12 : 13).fill('same_age_group'),
      ...Array(group === 'under_19' ? 13 : 12).fill('cross_age_group')];
    for (let i = kinds.length - 1; i > 0; i -= 1) { const j = rng.int(0, i); [kinds[i], kinds[j]] = [kinds[j], kinds[i]]; }
    personas.filter((p) => p.age_group === group).forEach((p, i) => plan.set(p.persona_id, kinds[i]));
  }
  return plan;
}

export async function recordDataset(argv) {
  const extras = { siteUrl: 'http://127.0.0.1:5173', browser: 'firefox', executable: '/usr/bin/firefox', workers: 2, headed: false, singleSessionCohort: false };
  const extraKeys = { '--url': 'siteUrl', '--browser': 'browser', '--executable': 'executable', '--workers': 'workers' };
  const base = [];
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i] === '--headed') { extras.headed = true; continue; }
    if (argv[i] === '--single-session-cohort') { extras.singleSessionCohort = true; continue; }
    if (extraKeys[argv[i]]) { if (!argv[i + 1]) throw new Error(`Missing ${argv[i]} value`); extras[extraKeys[argv[i]]] = argv[++i]; }
    else base.push(argv[i]);
  }
  const options = parseArgs(base);
  if (!options) { console.log('Browser recordings: npm run generate -- [--out PATH] [--limit 100] [--sessions 6] [--baseline 3] [--rounds 6] [--headed] [--workers 2] [--url http://127.0.0.1:5173] [--browser firefox|chrome] [--executable PATH]'); return; }
  if (!base.includes('--out')) options.out = 'output/dataset';
  if (extras.singleSessionCohort) { options.sessions = 1; options.baseline = 0; }
  extras.workers = Number(extras.workers);
  if (!Number.isInteger(extras.workers) || extras.workers < 1 || extras.workers > 8) throw new Error('workers must be 1–8.');
  const site = new URL(extras.siteUrl);
  if (!['127.0.0.1', 'localhost', '[::1]'].includes(site.hostname)) throw new Error('Use a local development website URL for synthetic recordings.');
  const response = await fetch(new URL('/mines', site));
  if (!response.ok) throw new Error('Start the frontend with npm run dev first.');
  await access(extras.executable);
  const out = resolve(options.out);
  try { await access(out); throw new Error(`Output already exists: ${out}. Choose a new --out.`); }
  catch (error) { if (error.code !== 'ENOENT') throw error; }
  await mkdir(out, { recursive: true });
  for (const dir of ['samples', 'actions', 'labels']) await mkdir(join(out, dir));
  const personas = buildPersonas(options.seed, { ageEffects: options.ageEffects }).map((p) => ({ ...p,
    preferred_grid_size: [25, 36, 49, 64][Number(p.persona_id.split('_')[1]) % 4] }));
  await writeFile(join(out, 'personas.json'), JSON.stringify(personas, null, 2) + '\n');
  // Small smoke runs include both age cohorts instead of only the first cohort.
  const accounts = Array.from({ length: 50 }, (_, i) => [personas[i], personas[i + 50]]).flat().slice(0, options.limit);
  const plan = cohortPlan(personas, options.seed);
  const sessions = [], truths = [], metrics = [];
  const enrollmentMetrics = [];
  let next = 0;
  const browsers = [];
  const counts = { personas: 100, accounts_generated: options.limit, sessions: 0, samples: 0, actions: 0,
    no_handoff: 0, same_age_group: 0, cross_age_group: 0, selection_trials: 0, misclick_trials: 0 };
  async function checkpoint(complete = false) {
    const manifest = {
      schema_version: 2, generator_version: '2.0.0', synthetic: true,
      source: 'ghost-cursor-browser-recording', complete, options: { ...options, ...extras }, counts,
      recording_scope: 'Actual Mines game controls, board, and result dialog only. Header and other pages excluded.',
      clock: 't_ms is measured browser performance.now(). Visit calendar timestamps are simulated; recorded_at is the real capture date.',
      age_feature_policy: { exclude: ['previous_session_gap_ms', 'visit_gap_hours', 'preferred_hour', 'started_at', 'recorded_at'],
        predictor: 'Only the shared model kinematics exporter defines age-prediction inputs. Visit gaps use the same age-independent distribution.' },
      assumptions: ['Personas and decision parameters are synthetic; motions, keystrokes, input values and DOM outcomes are browser recordings.',
        'Grid preference is stable per account; it does not change at each round or at an operator handoff.',
        'Ghost Cursor paths control real page.mouse input; bets are entered with page.keyboard, including focus, select-all, erase, typing, and delays.',
        'Browser scheduling, crypto-random Mines outcomes and event timings are not exactly reproducible from a seed.',
        'Synthetic behavior is not evidence of real age-prediction accuracy. Telemetry API mocks are isolated to the automation browser.'],
    };
    await writeFile(join(out, 'manifest.json'), JSON.stringify(manifest, null, 2) + '\n');
  }
  await checkpoint();
  try {
    await Promise.all(Array.from({ length: Math.min(extras.workers, accounts.length) }, async () => {
      const browser = await puppeteer.launch({ browser: extras.browser, executablePath: extras.executable, headless: !extras.headed });
      browsers.push(browser);
      while (next < accounts.length) {
        const account = accounts[next++], rng = createRng(`${options.seed}:${account.persona_id}:visits`);
        let previous = null, duration = 0;
        for (let visit = 0; visit < options.sessions; visit += 1) {
          const baseline = visit < options.baseline, probe = visit - options.baseline;
          const kind = extras.singleSessionCohort ? plan.get(account.persona_id)
            : baseline || probe === 0 ? 'none' : probe === 1 ? 'same_age_group' : probe === 2 ? 'cross_age_group' : rng.pick(['none', 'same_age_group', 'cross_age_group']);
          const replacement = kind === 'none' ? null : rng.pick(personas.filter((p) => p.split === account.split && p.persona_id !== account.persona_id &&
            (kind === 'same_age_group' ? p.age_group === account.age_group : p.age_group !== account.age_group)));
          const timingAnomaly = !baseline && rng() < .2;
          let startMs = Date.parse(options.start) + account.preferred_hour * 3600_000;
          if (previous !== null) {
            startMs = previous + Math.max(duration + 60_000, (account.visit_gap_hours + rng.normal(0, account.visit_jitter_hours) + (timingAnomaly ? 8 : 0)) * 3600_000);
          }
          startMs = Math.round(startMs);
          const sessionId = options.sessions === 1 ? account.persona_id
            : `${account.persona_id}_visit_${String(visit + 1).padStart(2, '0')}`;
          const result = await recordSession(browser, { account, replacement, sessionId,
            seed: `${options.seed}:${sessionId}`, startMs, previousStartMs: previous, visitIndex: visit + 1,
            baseline, rounds: options.rounds, sampleMs: options.sampleMs, siteUrl: extras.siteUrl, timingAnomaly });
          if (extras.singleSessionCohort) {
            const cutoff = result.truth.handoff_ms ?? result.metadata.duration_ms / 2;
            result.metadata.baseline_cutoff_ms = cutoff;
            const enrollment = sessionMetrics({ metadata: { ...result.metadata, baseline: true, duration_ms: cutoff },
              samples: result.samples.filter((row) => row.t_ms < cutoff), actions: result.actions.filter((row) => row.t_ms < cutoff) });
            enrollment.enrollment_cutoff_ms = cutoff;
            enrollmentMetrics.push(enrollment);
          }
          await Promise.all([
            writeFile(join(out, 'samples', `${sessionId}.jsonl.gz`), gzipSync(jsonl(result.samples))),
            writeFile(join(out, 'actions', `${sessionId}.jsonl`), jsonl(result.actions)),
            writeFile(join(out, 'labels', `${sessionId}.jsonl`), jsonl(result.labels)),
          ]);
          sessions.push(result.metadata); truths.push(result.truth); metrics.push(sessionMetrics(result));
          await appendFile(join(out, 'sessions.jsonl'), jsonl([result.metadata]));
          await appendFile(join(out, 'session_labels.jsonl'), jsonl([result.truth]));
          counts.sessions += 1; counts.samples += result.samples.length; counts.actions += result.actions.length;
          counts.selection_trials += result.metadata.selection_trial_count; counts.misclick_trials += result.metadata.misclick_trial_count;
          counts[result.truth.handoff_kind === 'none' ? 'no_handoff' : result.truth.handoff_kind] += 1;
          previous = startMs; duration = result.metadata.duration_ms;
          console.log(`${sessionId}: ${result.samples.length} browser samples, ${result.metadata.rounds} rounds, ${result.truth.handoff_kind}`);
          await checkpoint();
        }
      }
    }));
    await writeFile(join(out, 'session_metrics.jsonl'), jsonl(metrics));
    await writeFile(join(out, 'baseline_profiles.json'), JSON.stringify(baselineProfiles(extras.singleSessionCohort ? enrollmentMetrics : metrics), null, 2) + '\n');
    await checkpoint(true);
    console.log(`Recorded ${counts.sessions} real website sessions in ${out}`);
  } finally { await Promise.all(browsers.map((browser) => browser.close())); }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try { await recordDataset(process.argv.slice(2)); }
  catch (error) { console.error(error.stack); process.exitCode = 1; }
}
