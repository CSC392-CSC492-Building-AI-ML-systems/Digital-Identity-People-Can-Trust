import { mkdir, writeFile, access } from 'node:fs/promises';
import { constants } from 'node:fs';
import { resolve, join } from 'node:path';
import { gzipSync } from 'node:zlib';
import { fileURLToPath } from 'node:url';
import { buildPersonas, createRng } from './personas.mjs';
import { simulateSession } from './simulate.mjs';
import { baselineProfiles, sessionMetrics } from './metrics.mjs';

export function parseArgs(argv) {
  const options = { out: 'output/mines-seed-392', seed: 392, sessions: 6, baseline: 3, rounds: 6, sampleMs: 20,
    limit: 100, start: '2026-01-01T00:00:00.000Z', ageEffects: 'scenario' };
  const map = { '--out': 'out', '--seed': 'seed', '--sessions': 'sessions', '--baseline': 'baseline',
    '--rounds': 'rounds', '--sample-ms': 'sampleMs', '--limit': 'limit', '--start': 'start', '--age-effects': 'ageEffects' };
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i] === '--help') return null;
    const key = map[argv[i]];
    if (!key || argv[i + 1] === undefined || argv[i + 1].startsWith('--')) throw new Error(`Unknown/incomplete option: ${argv[i]}`);
    const value = argv[++i];
    options[key] = ['out', 'start', 'ageEffects'].includes(key) ? value : Number(value);
  }
  for (const key of ['seed', 'sessions', 'baseline', 'rounds', 'sampleMs', 'limit']) {
    if (!Number.isInteger(options[key])) throw new Error(`${key} must be an integer.`);
  }
  if (options.baseline < 1 || options.sessions < options.baseline + 3) throw new Error('Need at least one baseline visit and three later visits (control, same-age handoff, cross-age handoff).');
  if (options.rounds < 3 || options.rounds > 100) throw new Error('rounds must be between 3 and 100.');
  if (options.sampleMs < 10 || options.sampleMs > 100) throw new Error('sample-ms must be between 10 and 100.');
  if (options.limit < 1 || options.limit > 100) throw new Error('limit must be between 1 and 100 (smoke runs only; personas always has 100).');
  if (!Number.isFinite(Date.parse(options.start))) throw new Error('start must be an ISO timestamp.');
  if (!['scenario', 'neutral'].includes(options.ageEffects)) throw new Error('age-effects must be scenario or neutral.');
  return options;
}

const jsonl = (rows) => rows.map((row) => JSON.stringify(row)).join('\n') + '\n';

export async function generate(options, progress = console.log) {
  const out = resolve(options.out);
  try { await access(out, constants.F_OK); throw new Error(`Output already exists: ${out}. Use a new --out directory to preserve prior data.`); }
  catch (error) { if (error.code !== 'ENOENT') throw error; }
  await mkdir(out, { recursive: true });
  for (const directory of ['samples', 'actions', 'labels']) await mkdir(join(out, directory));
  const personas = buildPersonas(options.seed, { ageEffects: options.ageEffects });
  const rng = createRng(`${options.seed}:visits`);
  await writeFile(join(out, 'personas.json'), JSON.stringify(personas, null, 2) + '\n');
  const sessions = [];
  const truth = [];
  const metrics = [];
  const counts = { personas: 100, accounts_generated: options.limit, sessions: 0, samples: 0, actions: 0,
    no_handoff: 0, same_age_group: 0, cross_age_group: 0, selection_trials: 0, misclick_trials: 0 };
  for (const account of personas.slice(0, options.limit)) {
    let previous = null;
    let previousDuration = 0;
    for (let visit = 0; visit < options.sessions; visit += 1) {
      const baseline = visit < options.baseline;
      const probe = visit - options.baseline;
      const kind = baseline || probe === 0 ? 'none' : probe === 1 ? 'same_age_group' : probe === 2 ? 'cross_age_group' : rng.pick(['none', 'same_age_group', 'cross_age_group']);
      const candidates = personas.filter((p) => p.split === account.split && p.persona_id !== account.persona_id &&
        (kind === 'same_age_group' ? p.age_group === account.age_group : p.age_group !== account.age_group));
      const replacement = kind === 'none' ? null : rng.pick(candidates);
      // Odd visiting hours are independent of operator switches and age. Normal
      // users also have occasional schedule changes; neither is an age label.
      const timingAnomaly = !baseline && rng() < 0.2;
      let startMs = Date.parse(options.start) + account.preferred_hour * 3600_000;
      if (previous !== null) {
        const approximate = previous + account.visit_gap_hours * 3600_000;
        startMs = Math.floor(approximate / 86400_000) * 86400_000 + account.preferred_hour * 3600_000;
        startMs += rng.normal(0, account.visit_jitter_hours) * 3600_000;
        if (timingAnomaly) startMs += rng.pick([-1, 1]) * rng.uniform(5, 10) * 3600_000;
        while (startMs <= previous + previousDuration + 60_000) startMs += 86400_000;
      }
      startMs = Math.round(startMs);
      const sessionId = `${account.persona_id}_visit_${String(visit + 1).padStart(2, '0')}`;
      const generated = simulateSession({ account, replacement, sessionId, seed: `${options.seed}:${sessionId}`,
        startMs, previousStartMs: previous, visitIndex: visit + 1, rounds: options.rounds,
        sampleMs: options.sampleMs, baseline, timingAnomaly });
      await Promise.all([
        writeFile(join(out, 'samples', `${sessionId}.jsonl.gz`), gzipSync(jsonl(generated.samples))),
        writeFile(join(out, 'actions', `${sessionId}.jsonl`), jsonl(generated.actions)),
        writeFile(join(out, 'labels', `${sessionId}.jsonl`), jsonl(generated.labels)),
      ]);
      sessions.push(generated.metadata);
      truth.push(generated.truth);
      metrics.push(sessionMetrics(generated));
      counts.sessions += 1;
      counts.samples += generated.samples.length;
      counts.actions += generated.actions.length;
      counts.selection_trials += generated.metadata.selection_trial_count;
      counts.misclick_trials += generated.metadata.misclick_trial_count;
      counts[generated.truth.handoff_kind === 'none' ? 'no_handoff' : generated.truth.handoff_kind] += 1;
      previous = startMs;
      previousDuration = generated.metadata.duration_ms;
    }
    progress(`${account.persona_id}: ${options.sessions} visits complete`);
  }
  await writeFile(join(out, 'sessions.jsonl'), jsonl(sessions));
  await writeFile(join(out, 'session_labels.jsonl'), jsonl(truth));
  await writeFile(join(out, 'session_metrics.jsonl'), jsonl(metrics));
  await writeFile(join(out, 'baseline_profiles.json'), JSON.stringify(baselineProfiles(metrics), null, 2) + '\n');
  const manifest = {
    schema_version: 1, synthetic: true, source: 'ghost-cursor-mines-simulator', generator_version: '1.0.0',
    ghost_cursor_version: '1.4.2', options, counts,
    age_effects: options.ageEffects ?? 'scenario',
    cohort: { under_19: { count: 50, age_range: [12, 18] }, '19_plus': { count: 50, age_range: [19, 70] } },
    split_policy: 'Persona-disjoint 70/10/20. Replacement actors belong to the same split as the account. No age/actor/intent labels are predictors.',
    recording_scope: 'Schematic Mines board and its game controls only; no logins, header, licence scans, or other pages.',
    clock: 't_ms is simulated elapsed time; started_at plus t_ms reconstructs synthetic UTC event times. This is not wall-clock browser observation.',
    units: { x: 'viewport CSS px', y: 'viewport CSS px', t_ms: 'ms', speed_px_s: 'px/s',
      vx_px_s: 'px/s', vy_px_s: 'px/s', acceleration_px_s2: 'px/s^2', jerk_px_s3: 'px/s^3', angle_rad: 'radians' },
    files: { personas: 'personas.json', sessions: 'sessions.jsonl', truth: 'session_labels.jsonl',
      samples: 'samples/{session_id}.jsonl.gz', actions: 'actions/{session_id}.jsonl', labels: 'labels/{session_id}.jsonl',
      metrics: 'session_metrics.jsonl', baseline_profiles: 'baseline_profiles.json' },
    assumptions: [
      'Ghost Cursor Bezier geometry with minimum-jerk time progression; no claim to reproduce measured human motor behavior.',
      options.ageEffects === 'neutral'
        ? 'Neutral ablation uses the same .102 selection-error center for both groups; age labels are retained.'
        : '12.8%/7.6% are selection-trial scenario centers from a small 12-14 vs 25-33 study averaged across mouse/touchpad; applying them to broader age groups and Mines is unvalidated.',
      'One selection trial can contain an off-target gap click and correction. Bomb losses are not misclicks.',
      options.ageEffects === 'neutral'
        ? 'Neutral ablation uses the same .64 continuation center for both age groups. No age dependence is imposed on speed, bets, or revisit frequency.'
        : 'Under-19 continuation has a higher assumed center (.70 vs .58), with broad overlap. No age dependence is imposed on speed, bets, or revisit frequency.',
      'Visit timing and same-user drift are assumptions. Timing anomalies occur independently of handoffs.',
      'Round outcomes follow Mines sampling without replacement and the frontend payout formula. Hidden bombs are never used to choose a tile.',
      'Baseline visits contain only the account actor. Later visits include unchanged controls and random within-session switches to same/cross-age actors.',
      'This dataset can test pipeline and anomaly scenarios. High synthetic accuracy does not validate age prediction or identity verification on real users.',
    ],
    references: [
      'https://github.com/Xetera/ghost-cursor',
      'https://mortenhertzum.dk/publ/IJHCI2010b.pdf',
    ],
  };
  await writeFile(join(out, 'manifest.json'), JSON.stringify(manifest, null, 2) + '\n');
  progress(`Saved ${counts.sessions} sessions / ${counts.samples} samples to ${out}`);
  return manifest;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    const options = parseArgs(process.argv.slice(2));
    if (options === null) console.log('npm run generate -- [--out PATH] [--seed 392] [--sessions 6] [--baseline 3] [--rounds 6] [--sample-ms 20] [--limit 100] [--start ISO_UTC] [--age-effects scenario|neutral]');
    else await generate(options);
  } catch (error) { console.error(error.message); process.exitCode = 1; }
}
