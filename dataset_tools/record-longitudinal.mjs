import { access, mkdir, readFile, writeFile, rename, readdir, open, unlink } from 'node:fs/promises';
import { resolve, join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { gzipSync } from 'node:zlib';
import { createHash } from 'node:crypto';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import puppeteer from 'puppeteer-core';
import { buildPersonas, createRng } from './personas.mjs';
import { buildLongitudinalPlan } from './longitudinal-plan.mjs';
import { recordSession } from './browser-recorder.mjs';
import { baselineProfiles, sessionMetrics } from './metrics.mjs';
import { startCaptureSite } from './capture-site.mjs';
import { validateDataset } from './validate.mjs';

const jsonl = (rows) => rows.map((row) => JSON.stringify(row)).join('\n') + (rows.length ? '\n' : '');
let atomicIndex = 0;
async function atomicWrite(filename, contents) {
  const temporary = `${filename}.tmp-${process.pid}-${atomicIndex++}`;
  await writeFile(temporary, contents); await rename(temporary, filename);
}
const hash = (bytes) => createHash('sha256').update(bytes).digest('hex');

export function parseOptions(args) {
  const options = { out: 'output/dataset-longitudinal', seed: 393, accounts: 100, sessions: 15,
    baseline: 3, minRounds: 1, maxRounds: 50, distribution: 'short-heavy', sampleMs: 20,
    workers: 4, url: 'http://127.0.0.1:5173', executable: '/usr/bin/firefox', browser: 'firefox',
    start: '2026-01-01T00:00:00Z', resume: false, headed: false, planOnly: false, ageEffects: 'scenario', siteDir: '../frontend_ui/dist' };
  const keys = { '--out': 'out', '--seed': 'seed', '--accounts': 'accounts', '--sessions': 'sessions',
    '--baseline': 'baseline', '--min-rounds': 'minRounds', '--max-rounds': 'maxRounds',
    '--distribution': 'distribution', '--sample-ms': 'sampleMs', '--workers': 'workers',
    '--url': 'url', '--executable': 'executable', '--browser': 'browser', '--start': 'start', '--age-effects': 'ageEffects', '--site-dir': 'siteDir' };
  const strings = new Set(['out', 'distribution', 'url', 'executable', 'browser', 'start', 'ageEffects', 'siteDir']);
  for (let i = 0; i < args.length; i += 1) {
    const flag = args[i];
    if (flag === '--plan-only') { options.planOnly = true; continue; }
    if (flag === '--resume' || flag === '--headed') { options[flag.slice(2)] = true; continue; }
    if (flag === '--help') return null;
    const key = keys[flag];
    if (!key || args[i + 1] === undefined || args[i + 1].startsWith('--')) throw new Error(`Invalid option ${flag}`);
    const value = args[++i]; options[key] = strings.has(key) ? value : Number(value);
  }
  for (const key of Object.keys(options).filter((key) => typeof options[key] === 'number')) if (!Number.isInteger(options[key])) throw new Error(`${key} must be an integer`);
  if (options.accounts < 1 || options.accounts > 100 || options.workers < 1 || options.workers > 8) throw new Error('accounts must be 1–100; workers must be 1–8');
  if (options.sampleMs < 10 || options.sampleMs > 100) throw new Error('sample-ms must be 10–100');
  if (!Number.isFinite(Date.parse(options.start))) throw new Error('Invalid start date');
  if (!['localhost', '127.0.0.1', '[::1]'].includes(new URL(options.url).hostname)) throw new Error('Use a local development website');
  return options;
}

export async function recordLongitudinal(options) {
  const lockPath = `${resolve(options.out)}.lock`;
  await mkdir(dirname(lockPath), { recursive: true });
  let lock;
  try { lock = await open(lockPath, 'wx'); }
  catch (error) {
    if (error.code !== 'EEXIST') throw error;
    const owner = JSON.parse(await readFile(lockPath, 'utf8'));
    if (!Number.isInteger(owner.pid)) throw new Error('Invalid capture lock; cannot verify ownership');
    try { process.kill(owner.pid, 0); throw new Error(`Capture is already running as PID ${owner.pid}`); }
    catch (running) { if (running.code !== 'ESRCH') throw running; }
    await unlink(lockPath); lock = await open(lockPath, 'wx');
  }
  await lock.writeFile(JSON.stringify({ pid: process.pid, started_at: new Date().toISOString() }));
  try { return await runCapture(options); }
  finally { await lock.close(); await unlink(lockPath); }
}

async function runCapture(options) {
  const full = buildLongitudinalPlan(buildPersonas(options.seed, { ageEffects: options.ageEffects }), {
    seed: options.seed, sessionsPerUser: options.sessions, baselineSessions: options.baseline,
    minRounds: options.minRounds, maxRounds: options.maxRounds, roundDistribution: options.distribution,
  });
  const accounts = Array.from({ length: 50 }, (_, i) => [full.personas[i], full.personas[i + 50]]).flat().slice(0, options.accounts);
  const accountIds = new Set(accounts.map((p) => p.persona_id));
  const sessions = full.sessions.filter((s) => accountIds.has(s.account_persona_id));
  const plan = { ...full, sessions, options: { ...options, resume: undefined }, planned_sessions: sessions.length,
    planned_rounds: sessions.reduce((sum, s) => sum + s.rounds, 0) };
  const out = resolve(options.out);
  const sourceRoot = fileURLToPath(new URL('.', import.meta.url));
  const recorderDigest = hash(Buffer.concat(await Promise.all(['browser-recorder.mjs', 'behavior-policy.mjs']
    .map((name) => readFile(join(sourceRoot, name))))));
  const planDigest = hash(JSON.stringify({ sessions, personas: full.personas, sampleMs: options.sampleMs, start: options.start, recorderDigest }));
  let exists = false;
  try { await access(out); exists = true; } catch { /* New capture. */ }
  if (exists && !options.resume) throw new Error(`Output exists: ${out}; use --resume to continue the same plan`);
  await mkdir(out, { recursive: true });
  for (const folder of ['samples', 'actions', 'labels', 'records']) await mkdir(join(out, folder), { recursive: true });
  if (exists) {
    const saved = JSON.parse(await readFile(join(out, 'plan.json'), 'utf8'));
    if (saved.plan_digest !== planDigest) throw new Error('Resume options differ from the saved plan; use its original seed/cohort/round options');
  } else {
    await atomicWrite(join(out, 'plan.json'), JSON.stringify({ ...plan, plan_digest: planDigest, recorder_digest: recorderDigest }, null, 2) + '\n');
    await atomicWrite(join(out, 'personas.json'), JSON.stringify(full.personas, null, 2) + '\n');
  }
  const records = new Map();
  for (const file of await readdir(join(out, 'records'))) {
    if (!file.endsWith('.json')) continue;
    const record = JSON.parse(await readFile(join(out, 'records', file), 'utf8'));
    if (!sessions.some((s) => s.session_id === record.metadata.session_id)) throw new Error(`Unplanned record ${file}`);
    for (const artifact of record.artifacts) {
      if (hash(await readFile(join(out, artifact.path))) !== artifact.sha256) throw new Error(`Changed recording artifact: ${artifact.path}`);
    }
    records.set(record.metadata.session_id, record);
  }
  let checkpoints = Promise.resolve();
  function checkpoint(complete = false, failure = null, status = null) {
    checkpoints = checkpoints.then(async () => {
      const completed = [...records.values()].sort((a, b) => a.metadata.session_id.localeCompare(b.metadata.session_id));
      const counts = { personas: 100, accounts_generated: options.accounts, sessions: completed.length,
        rounds: completed.reduce((sum, r) => sum + r.metadata.rounds, 0), samples: 0, actions: 0,
        no_handoff: 0, same_age_group: 0, cross_age_group: 0, selection_trials: 0, misclick_trials: 0,
        session_start: 0, between_rounds: 0, mid_round: 0, boundary_operator_changes: 0 };
      for (const record of completed) {
        const m = record.metadata, truth = record.truth;
        counts.samples += m.sample_count; counts.actions += record.action_count;
        counts.selection_trials += m.selection_trial_count; counts.misclick_trials += m.misclick_trial_count;
        counts[truth.handoff_kind === 'none' ? 'no_handoff' : truth.handoff_kind] += 1;
        if (truth.handoff_mode !== 'none') counts[truth.handoff_mode] += 1;
        if (truth.boundary_operator_changed) counts.boundary_operator_changes += 1;
      }
      await atomicWrite(join(out, 'sessions.jsonl'), jsonl(completed.map((r) => r.metadata)));
      await atomicWrite(join(out, 'session_labels.jsonl'), jsonl(completed.map((r) => r.truth)));
      await atomicWrite(join(out, 'session_metrics.jsonl'), jsonl(completed.map((r) => r.metrics)));
      await atomicWrite(join(out, 'baseline_profiles.json'), JSON.stringify(baselineProfiles(completed.map((r) => r.metrics)), null, 2) + '\n');
      await atomicWrite(join(out, 'manifest.json'), JSON.stringify({ schema_version: 3, generator_version: '3.0.0',
        synthetic: true, source: 'ghost-cursor-browser-recording', complete,
        status: status ?? (failure ? 'interrupted' : complete ? 'recorded' : 'recording'), last_error: failure,
        options: { ...options, sessions: options.sessions, baseline: options.baseline, limit: options.accounts },
        plan_digest: planDigest, recorder_digest: recorderDigest, planned_sessions: sessions.length, planned_rounds: plan.planned_rounds, counts,
        recording_scope: 'Actual Mines board, game controls and result dialog only. Browser mouse/key/input events and visible snapshots.',
        pause_policy: 'Shared ordinary/rest pauses in every scenario. No extra wait at handoff. Pause draws never inspect age or handoff labels.',
        round_count_policy: full.config.round_count_policy,
        age_feature_policy: { excluded: ['previous_session_gap_ms', 'visit_gap_hours', 'preferred_hour', 'started_at', 'recorded_at', 'handoff_mode', 'pause_kind', 'persona_id'] },
        clocks: 'Measured browser performance.now() within each visit; simulated UTC calendar/gaps between visits.',
        labels: 'operator_changed compares current actor to enrolled account holder. boundary_operator_changed compares consecutive sessions. They are distinct targets.',
        references: ['https://pmc.ncbi.nlm.nih.gov/articles/PMC11368930/', 'https://github.com/Xetera/ghost-cursor'],
        assumptions: ['Synthetic persona age tendencies do not establish real human age-prediction accuracy.',
          'Short-heavy bounded lengths are an explicit simulation design, not a measured Mines session distribution.',
          'The quoted casino study does not measure Mines rounds. Labels never enter kinematic predictors.',
          'First three visits enroll the account holder. Later actors stay within the same persona-disjoint split.',
          'One-round between-round scenarios become mid-round without length resampling; the fallback is recorded in plan.json.',
          'Browser scheduling and random game outcomes mean exact event streams are not seed-reproducible.'],
      }, null, 2) + '\n');
    });
    return checkpoints;
  }
  async function finishExports() {
    await checkpoint(true, null, 'validating');
    const validation = await validateDataset(out);
    await atomicWrite(join(out, 'validation.json'), JSON.stringify(validation, null, 2) + '\n');
    await checkpoint(true, null, 'exporting');
    for (const script of ['export_features.py', 'export_longitudinal_features.py']) {
      const result = await promisify(execFile)('python3', [join(sourceRoot, script), out], { maxBuffer: 4 * 1024 * 1024 });
      await atomicWrite(join(out, `${script}.log`), result.stdout + result.stderr);
    }
    await checkpoint(true, null, 'ready');
  }
  await checkpoint(records.size === sessions.length);
  if (options.planOnly) {
    await checkpoint(false, null, 'planned');
    console.log(`Prepared ${sessions.length} sessions / ${plan.planned_rounds} rounds; no browser capture started.`);
    return;
  }
  if (records.size === sessions.length) { await finishExports(); console.log('All planned recordings and feature exports are ready.'); return; }
  const people = new Map(full.personas.map((p) => [p.persona_id, p]));
  let nextAccount = 0, failure = null;
  const browsers = new Set();
  const launchBrowser = async () => {
    const browser = await puppeteer.launch({ browser: options.browser, executablePath: options.executable, headless: !options.headed });
    browsers.add(browser);
    return browser;
  };
  const closeBrowser = async (browser) => {
    if (!browsers.has(browser)) return;
    await browser.close();
    browsers.delete(browser);
  };
  let captureSite;
  const stop = () => { failure ??= new Error('Capture interrupted; resume with the same command and --resume'); };
  process.on('SIGINT', stop); process.on('SIGTERM', stop);
  const began = Date.now();
  try {
    await access(options.executable);
    captureSite = await startCaptureSite({ sourceDirectory: resolve(options.siteDir), snapshotDirectory: join(out, 'site_assets') });
    try {
      const previousSite = JSON.parse(await readFile(join(out, 'site.json'), 'utf8'));
      if (previousSite.digest !== captureSite.digest) throw new Error('Frozen website bytes changed; refusing to mix builds in one dataset');
    } catch (error) { if (error.code !== 'ENOENT') throw error; }
    await atomicWrite(join(out, 'site.json'), JSON.stringify({ digest: captureSite.digest, source_directory: resolve(options.siteDir) }, null, 2) + '\n');
    const results = await Promise.allSettled(Array.from({ length: Math.min(options.workers, accounts.length) }, async () => {
      while (!failure && nextAccount < accounts.length) {
        const account = accounts[nextAccount++];
        const accountSessions = sessions.filter((s) => s.account_persona_id === account.persona_id);
        if (accountSessions.every((row) => records.has(row.session_id))) continue;
        // Bound native browser memory to one account's schedule, including on resume.
        let browser = await launchBrowser();
        try {
          const scheduleRng = createRng(`${options.seed}:${account.persona_id}:calendar`);
          let previous = null;
          for (const row of accountSessions) {
            const firstStart = Date.parse(options.start) + account.preferred_hour * 3600_000;
            const gap = Math.max(60_000, (account.visit_gap_hours + scheduleRng.normal(0, account.visit_jitter_hours)) * 3600_000);
            const startMs = previous ? Math.round(previous.metadata.start_ms + previous.metadata.duration_ms + gap) : Math.round(firstStart);
            if (records.has(row.session_id)) { previous = records.get(row.session_id); continue; }
            if (failure) break;
            const recordingOptions = { account, startingActor: people.get(row.starting_actor_id),
              replacement: row.replacement_actor_id ? people.get(row.replacement_actor_id) : null,
              handoffMode: row.handoff_mode, handoffRound: row.handoff_round,
              handoffAfterSelections: row.handoff_after_selections, previousActorId: row.previous_actor_id,
              sessionId: row.session_id, seed: row.seed, visitIndex: row.visit_index, baseline: row.baseline,
              rounds: row.rounds, sampleMs: options.sampleMs, siteUrl: captureSite.url,
              shouldStop: () => failure !== null,
              startMs, previousStartMs: previous?.metadata.start_ms ?? null, timingAnomaly: false };
            let result;
            for (let attempt = 1; attempt <= 3; attempt += 1) {
              try {
                result = await recordSession(browser, recordingOptions);
                result.metadata.capture_attempt = attempt;
                break;
              } catch (error) {
                if (failure || attempt === 3) throw error;
                console.error(`Retry ${row.session_id} after attempt ${attempt}: ${error.message}`);
                if (!browser.connected) {
                  await closeBrowser(browser);
                  browser = await launchBrowser();
                }
              }
            }
            if (result.metadata.ending_actor_persona_id !== row.ending_actor_id) throw new Error(`Scheduled handoff did not occur: ${row.session_id}`);
            result.metadata.site_digest = captureSite.digest;
            result.metadata.planned_handoff_mode = row.planned_handoff_mode;
            result.metadata.handoff_mode_fallback = row.handoff_mode_fallback;
            const files = [
              { path: `samples/${row.session_id}.jsonl.gz`, bytes: gzipSync(jsonl(result.samples)) },
              { path: `actions/${row.session_id}.jsonl`, bytes: Buffer.from(jsonl(result.actions)) },
              { path: `labels/${row.session_id}.jsonl`, bytes: Buffer.from(jsonl(result.labels)) },
            ];
            for (const file of files) await atomicWrite(join(out, file.path), file.bytes);
            const record = { metadata: result.metadata, truth: result.truth, metrics: sessionMetrics(result),
              action_count: result.actions.length, artifacts: files.map((f) => ({ path: f.path, sha256: hash(f.bytes) })) };
            await atomicWrite(join(out, 'records', `${row.session_id}.json`), JSON.stringify(record) + '\n');
            records.set(row.session_id, record); previous = record;
            await checkpoint();
            console.log(`${records.size}/${sessions.length} ${row.session_id}: ${row.rounds} rounds, ${row.handoff_mode}, ${result.samples.length} samples`);
          }
        } finally {
          await closeBrowser(browser);
        }
      }
    }).map((pending) => pending.catch((error) => { failure ??= error; throw error; })));
    failure ??= results.find((r) => r.status === 'rejected')?.reason ?? null;
    await checkpoint(!failure && records.size === sessions.length, failure?.message ?? null);
    if (failure) throw failure;
    await finishExports();
    console.log(`CAPTURE COMPLETE: ${records.size} sessions, ${plan.planned_rounds} rounds, ${((Date.now() - began) / 3600_000).toFixed(2)} hours`);
  } catch (error) {
    await checkpoint(false, error.message);
    throw error;
  } finally {
    process.off('SIGINT', stop); process.off('SIGTERM', stop);
    await Promise.allSettled([...browsers].map(closeBrowser));
    await captureSite?.close();
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    const options = parseOptions(process.argv.slice(2));
    if (!options) console.log('npm run generate:longitudinal -- [--out output/dataset-longitudinal] [--resume] [--accounts 100] [--sessions 15] [--min-rounds 1] [--max-rounds 50] [--workers 4] [--url http://127.0.0.1:5173]');
    else await recordLongitudinal(options);
  } catch (error) { console.error(error.stack); process.exitCode = 1; }
}
