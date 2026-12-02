/** Validate the generated dataset without treating synthetic labels as predictors. */
import { readFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { gunzipSync } from 'node:zlib';

function check(condition, message) {
  if (!condition) throw new Error(message);
}
const finite = (value) => typeof value === 'number' && Number.isFinite(value);
const positiveInteger = (value) => Number.isInteger(value) && value > 0;
const close = (left, right) => Math.abs(left - right) < 0.011;
const roundMoney = (value) => Math.round(value * 100) / 100;
const source = 'ghost-cursor-mines-simulator';
const browserSource = 'ghost-cursor-browser-recording';
const forbidden = new Set(['actor_persona_id', 'account_persona_id', 'replacement_persona_id',
  'age', 'age_group', 'under_19', 'account_under_19', 'is_minor', 'operator_changed',
  'handoff', 'handoff_ms', 'handoff_kind', 'misclick', 'intended_target', 'bombs', 'split', 'baseline']);

function noLabels(value, context) {
  if (!value || typeof value !== 'object') return;
  for (const [key, item] of Object.entries(value)) {
    check(!forbidden.has(key), `${context}: leaked label ${key}`);
    noLabels(item, context);
  }
}

async function readJsonl(path, compressed = false) {
  const bytes = await readFile(path);
  const text = compressed ? gunzipSync(bytes).toString('utf8') : bytes.toString('utf8');
  return text.split('\n').filter((line) => line.trim()).map((line, index) => {
    try { return JSON.parse(line); }
    catch { throw new Error(`${path}:${index + 1}: invalid JSON`); }
  });
}

function inBox(point, box) {
  return finite(point.x) && finite(point.y) && point.x >= box.x - 0.001 && point.y >= box.y - 0.001 &&
    point.x <= box.x + box.width + 0.001 && point.y <= box.y + box.height + 0.001;
}

function chronology(rows, duration, context, strict = false) {
  let previous = -1;
  for (const row of rows) {
    check(finite(row.t_ms) && row.t_ms >= 0 && row.t_ms <= duration + 0.001,
      `${context}: timestamp outside session`);
    check(strict ? row.t_ms > previous : row.t_ms >= previous, `${context}: unordered timestamps`);
    previous = row.t_ms;
  }
}

function validateRounds(actions, labels, metadata, context) {
  const browser = metadata.source === browserSource;
  const layouts = new Map(labels.filter((row) => row.event === 'round_layout').map((row) => [row.round, row]));
  const starts = actions.filter((row) => row.event === 'round_started');
  const ends = actions.filter((row) => row.event === 'round_ended');
  check(starts.length === metadata.rounds && ends.length === metadata.rounds && (browser || layouts.size === metadata.rounds),
    `${context}: round count mismatch`);
  let wallet = 1000;
  for (let round = 0; round < metadata.rounds; round += 1) {
    const start = starts[round];
    const end = ends[round];
    const layout = layouts.get(round);
    check(start.round === round && end.round === round && (browser || layout), `${context}: missing round ${round}`);
    check([25, 36, 49, 64].includes(start.grid_size), `${context}: invalid grid size`);
    check(positiveInteger(start.mines) && start.mines < start.grid_size, `${context}: invalid mines`);
    check(finite(start.bet) && start.bet > 0 && start.bet <= start.balance_before,
      `${context}: invalid bet`);
    if (wallet < 0.01) wallet = 1000;
    check(close(start.balance_before, wallet), `${context}: wallet discontinuity`);
    wallet = roundMoney(wallet - start.bet);
    check(close(start.balance, wallet), `${context}: incorrect bet debit`);
    if (!browser) check(Array.isArray(layout.bombs) && layout.bombs.length === start.mines &&
      new Set(layout.bombs).size === start.mines && layout.bombs.every((tile) => Number.isInteger(tile) && tile >= 0 && tile < start.grid_size),
    `${context}: invalid hidden round layout`);
    const bombs = new Set(browser ? actions.filter((row) => row.round === round && row.event === 'tile_revealed' && row.outcome === 'bomb').map((row) => row.tile) : layout.bombs);
    const seen = new Set();
    let safe = 0;
    let lost = false;
    const reveals = actions.filter((row) => row.event === 'tile_revealed' && row.round === round);
    for (const reveal of reveals) {
      check(!lost && !seen.has(reveal.tile) && Number.isInteger(reveal.tile) && reveal.tile >= 0 && reveal.tile < start.grid_size,
        `${context}: illegal tile reveal`);
      seen.add(reveal.tile);
      lost = bombs.has(reveal.tile);
      if (!lost) safe += 1;
      check(reveal.outcome === (lost ? 'bomb' : 'diamond') && reveal.diamonds_found === safe,
        `${context}: reveal disagrees with round layout`);
      check(reveal.t_ms >= start.t_ms && reveal.t_ms <= end.t_ms, `${context}: reveal outside round`);
    }
    check(['lost', 'won', 'cashed-out'].includes(end.status), `${context}: invalid outcome`);
    check(end.diamonds_found === safe && close(end.bet, start.bet), `${context}: invalid round result`);
    if (end.status === 'lost') check(lost, `${context}: loss without bomb`);
    if (end.status === 'won') check(!lost && safe === start.grid_size - start.mines, `${context}: premature win`);
    if (end.status === 'cashed-out') {
      check(!lost && safe > 0 && safe < start.grid_size - start.mines, `${context}: invalid cashout`);
      check(actions.some((row) => row.round === round && row.event === 'decision' && row.choice === 'cashout'),
        `${context}: cashout without decision`);
    }
    if (end.status !== 'lost') {
      let multiplier = 1;
      for (let i = 0; i < safe; i += 1) multiplier *= (start.grid_size - i) / (start.grid_size - start.mines - i);
      wallet = roundMoney(wallet + start.bet * multiplier);
    }
    check(close(end.balance, wallet), `${context}: payout mismatch`);
  }
}

export async function validateDataset(directory) {
  const dir = resolve(directory);
  const manifest = JSON.parse(await readFile(join(dir, 'manifest.json'), 'utf8'));
  const personas = JSON.parse(await readFile(join(dir, 'personas.json'), 'utf8'));
  const sessions = await readJsonl(join(dir, 'sessions.jsonl'));
  const truth = await readJsonl(join(dir, 'session_labels.jsonl'));
  const browser = manifest.source === browserSource;
  check(manifest.synthetic === true && [source, browserSource].includes(manifest.source), 'Dataset must identify its synthetic source.');
  check(!browser || manifest.complete === true, 'Browser recording run is not complete yet.');
  check(Array.isArray(personas) && personas.length === 100, 'Expected exactly 100 personas.');
  const people = new Map(personas.map((persona) => [persona.persona_id, persona]));
  check(people.size === 100 && !people.has(undefined), 'Persona IDs must be unique.');
  for (const group of ['under_19', '19_plus']) {
    const cohort = personas.filter((persona) => persona.age_group === group);
    check(cohort.length === 50, `Expected 50 ${group} personas.`);
    for (const persona of cohort) {
      check(Number.isInteger(persona.age) && (group === 'under_19' ? persona.age >= 12 && persona.age < 19 : persona.age >= 19 && persona.age <= 70),
        `Invalid age for ${persona.persona_id}.`);
    }
    for (const [split, count] of [['train', 35], ['validation', 5], ['test', 10]]) {
      check(cohort.filter((persona) => persona.split === split).length === count, `Incorrect ${group} ${split} count.`);
    }
  }
  const truths = new Map(truth.map((row) => [row.session_id, row]));
  check(truths.size === truth.length && truth.length === sessions.length, 'Duplicate or missing session truth.');
  const ids = new Set();
  const accounts = new Map();
  const counts = { personas: 100, accounts_generated: 0, sessions: sessions.length, samples: 0, actions: 0,
    no_handoff: 0, same_age_group: 0, cross_age_group: 0, selection_trials: 0, misclick_trials: 0 };
  for (const metadata of sessions) {
    const id = metadata.session_id;
    check(typeof id === 'string' && /^[\w-]+$/.test(id) && !ids.has(id), 'Invalid or duplicate session ID.');
    ids.add(id);
    const context = `Session ${id}`;
    const account = people.get(metadata.account_persona_id);
    const actual = truths.get(id);
    check(account && actual && actual.account_persona_id === account.persona_id, `${context}: account mismatch`);
    check(actual.account_under_19 === (account.age < 19), `${context}: account age label mismatch`);
    check(metadata.synthetic === true && metadata.source === manifest.source, `${context}: missing synthetic source`);
    check(metadata.split === account.split, `${context}: account split mismatch`);
    check(finite(metadata.duration_ms) && metadata.duration_ms > 0 && positiveInteger(metadata.rounds), `${context}: invalid duration/rounds`);
    const { viewport, layout } = metadata;
    check(viewport && finite(viewport.width) && viewport.width > 0 && finite(viewport.height) && viewport.height > 0,
      `${context}: invalid viewport`);
    check(layout?.game && inBox(layout.game, { x: 0, y: 0, ...viewport }) &&
      finite(layout.game.width) && layout.game.width > 0 && finite(layout.game.height) && layout.game.height > 0 &&
      layout.game.x + layout.game.width <= viewport.width && layout.game.y + layout.game.height <= viewport.height,
    `${context}: invalid game bounds`);
    const interval = metadata.sample_interval_ms;
    check(positiveInteger(interval) && interval === manifest.options.sampleMs, `${context}: sample period mismatch`);
    const samples = await readJsonl(join(dir, 'samples', `${id}.jsonl.gz`), true);
    const actions = await readJsonl(join(dir, 'actions', `${id}.jsonl`));
    const labels = await readJsonl(join(dir, 'labels', `${id}.jsonl`));
    check(samples.length === metadata.sample_count && samples.length > 0, `${context}: sample count mismatch`);
    chronology(samples, metadata.duration_ms, context, true);
    chronology(actions, metadata.duration_ms, `${context} actions`);
    chronology(labels, metadata.duration_ms, `${context} labels`);
    samples.forEach((sample, index) => {
      noLabels(sample, context);
      check(sample.event === 'sample' && (browser || sample.t_ms === index * interval), `${context}: broken sample cadence`);
      check(inBox(sample, layout.game) && inBox(sample, { x: 0, y: 0, ...viewport }), `${context}: coordinates outside Mines scope`);
    });
    if (!browser) check(metadata.duration_ms - samples.at(-1).t_ms < interval + 0.001, `${context}: incomplete sample stream`);
    const eventIds = new Map();
    actions.forEach((action) => {
      noLabels(action, `${context} action`);
      if (!(browser && action.event_id === undefined)) {
        check(positiveInteger(action.event_id) && !eventIds.has(action.event_id), `${context}: duplicate action ID`);
        eventIds.set(action.event_id, action);
      }
      if ('x' in action || 'y' in action) check(inBox(action, layout.game), `${context}: action outside Mines scope`);
    });
    const operators = labels.filter((label) => label.event === 'operator_start');
    check(operators.length >= 1 && operators.length <= 2 && operators[0].t_ms === 0 &&
      operators[0].actor_persona_id === account.persona_id && operators[0].operator_changed === false,
    `${context}: invalid initial operator`);
    for (const operator of operators) {
      const actor = people.get(operator.actor_persona_id);
      check(actor && actor.split === metadata.split && operator.under_19 === (actor.age < 19), `${context}: actor label or split mismatch`);
    }
    check(typeof actual.handoff === 'boolean' && actual.handoff === (operators.length === 2), `${context}: handoff count mismatch`);
    check(!metadata.baseline || !actual.handoff, `${context}: baseline contains a handoff`);
    if (actual.handoff) {
      const replacement = people.get(actual.replacement_persona_id);
      check(replacement && replacement.persona_id !== account.persona_id && replacement.split === account.split,
        `${context}: invalid replacement persona`);
      check(operators[1].actor_persona_id === replacement.persona_id && operators[1].operator_changed === true &&
        actual.handoff_ms === operators[1].t_ms && actual.handoff_ms > 0, `${context}: switch timing mismatch`);
      check(actual.handoff_kind === (account.age_group === replacement.age_group ? 'same_age_group' : 'cross_age_group'),
        `${context}: handoff kind mismatch`);
    } else {
      check(actual.handoff_ms === null && actual.replacement_persona_id === null && actual.handoff_kind === 'none', `${context}: unexpected handoff labels`);
    }
    const trials = labels.filter((label) => label.event === 'selection_trial');
    for (const trial of trials) {
      const action = browser ? actions.filter((row) => row.event === 'click' && row.t_ms <= trial.t_ms).at(-1) : eventIds.get(trial.event_id);
      check(action?.event === 'click' && (browser || action.t_ms === trial.t_ms) && typeof trial.misclick === 'boolean', `${context}: invalid selection trial`);
    }
    check(trials.filter((trial) => !trial.misclick).length === metadata.selection_trial_count &&
      trials.filter((trial) => trial.misclick).length === metadata.misclick_trial_count,
    `${context}: selection counts mismatch`);
    check(actions.filter((action) => action.event === 'click').length === metadata.click_count, `${context}: click count mismatch`);
    validateRounds(actions, labels, metadata, context);
    if (browser) {
      const starts = actions.filter((row) => row.event === 'round_started');
      check(new Set(starts.map((row) => row.grid_size)).size === 1, `${context}: grid changed during session`);
      for (const start of starts) {
        const inputs = actions.filter((row) => row.round === start.round && row.event === 'input' && row.target === 'bet-amount' && row.t_ms <= start.t_ms);
        check(inputs.length > 1 && Number(inputs.at(-1).value) === start.bet, `${context}: bet was not typed into website`);
      }
    }
    if (!accounts.has(account.persona_id)) accounts.set(account.persona_id, []);
    accounts.get(account.persona_id).push(metadata);
    counts.samples += samples.length;
    counts.actions += actions.length;
    counts.selection_trials += metadata.selection_trial_count;
    counts.misclick_trials += metadata.misclick_trial_count;
    counts[actual.handoff_kind === 'none' ? 'no_handoff' : actual.handoff_kind] += 1;
  }
  for (const [account, visits] of accounts) {
    visits.sort((left, right) => left.visit_index - right.visit_index);
    check(visits.length === manifest.options.sessions, `${account}: visit count mismatch`);
    visits.forEach((visit, index) => {
      check(visit.visit_index === index + 1 && visit.baseline === (index < manifest.options.baseline), `${account}: baseline/visit sequence mismatch`);
      check(Date.parse(visit.started_at) === visit.start_ms, `${account}: invalid synthetic UTC time`);
      const previous = visits[index - 1];
      if (!previous) check(visit.previous_session_gap_ms === null, `${account}: first visit has prior gap`);
      else check(visit.start_ms > previous.start_ms + previous.duration_ms &&
        visit.previous_session_gap_ms === visit.start_ms - previous.start_ms, `${account}: invalid revisit gap`);
    });
  }
  counts.accounts_generated = accounts.size;
  check(accounts.size === manifest.options.limit, 'Generated account count differs from requested limit.');
  for (const [key, value] of Object.entries(counts)) check(manifest.counts[key] === value, `Manifest ${key} count mismatch.`);
  return { valid: true, ...counts };
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    check(process.argv.length === 3, 'Usage: node validate.mjs DATASET_DIRECTORY');
    console.log(JSON.stringify(await validateDataset(process.argv[2]), null, 2));
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
