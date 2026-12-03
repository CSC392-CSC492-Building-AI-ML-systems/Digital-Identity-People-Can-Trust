import { performance } from 'node:perf_hooks';
import { createRng } from './personas.mjs';
import { motionRoute } from './simulate.mjs';
import { createBehaviorPolicy } from './behavior-policy.mjs';

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, Math.max(0, ms)));
const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));

/** Runs INSIDE the browser. All event timestamps come from performance.now(). */
export function installRecorder({ sampleMs }) {
  const origin = performance.now();
  const actions = [], samples = [];
  let latest = null, lastState = '', eventId = 0;
  const api = {
    round: 0,
    now: () => performance.now() - origin,
    log(event, fields = {}) {
      const row = { event_id: ++eventId, event, t_ms: performance.now() - origin, round: api.round, ...fields };
      actions.push(row); return row;
    },
  };
  window.__minesRecorder = api;
  const inGame = (target) => target instanceof Element && target.closest('[data-mines-game], [data-mines-dialog]');
  const targetName = (target) => {
    const tile = target.closest('[data-mines-tile]');
    if (tile) return `tile_${tile.dataset.minesTile}`;
    const control = target.closest('[data-mines-action]');
    if (control) return control.dataset.minesAction;
    return target.closest('[data-mines-board]') ? 'board_gap' : 'game';
  };
  function snapshot() {
    const game = document.querySelector('[data-mines-game]');
    if (!game) return;
    const state = {
      balance: Number(game.dataset.balance), round_status: game.dataset.roundStatus,
      grid_size: Number(game.dataset.gridSize), mines: Number(game.dataset.mines), bet: Number(game.dataset.bet),
      bet_input: document.querySelector('#bet-amount').value,
      dialog_open: Boolean(document.querySelector('[data-mines-dialog]')),
      revealed: [...document.querySelectorAll('[data-mines-tile][data-revealed="true"]')].map((tile) => ({ tile: Number(tile.dataset.minesTile), outcome: tile.dataset.outcome })),
      visible_tiles: [...document.querySelectorAll('[data-mines-tile]')].filter((tile) => tile.dataset.outcome !== 'hidden').map((tile) => ({ tile: Number(tile.dataset.minesTile), outcome: tile.dataset.outcome })),
    };
    const serialized = JSON.stringify(state);
    if (serialized !== lastState) { lastState = serialized; api.log('snapshot', { state }); }
  }
  const move = (event) => { latest = inGame(event.target) ? { x: event.clientX, y: event.clientY } : null; };
  document.addEventListener('pointermove', move);
  const clear = () => { latest = null; };
  document.addEventListener('mouseleave', clear); window.addEventListener('blur', clear);
  const handlers = [];
  for (const event of ['pointerdown', 'pointerup', 'click', 'input', 'keydown', 'keyup']) {
    const handler = (value) => {
      if (!inGame(value.target)) return;
      const fields = { target: targetName(value.target) };
      if (event.startsWith('pointer') || event === 'click') {
        fields.x = value.clientX; fields.y = value.clientY;
      }
      if (event === 'input') fields.value = value.target.value;
      if (event.startsWith('key')) fields.key = value.key;
      api.log(event, fields);
      queueMicrotask(snapshot);
    };
    document.addEventListener(event, handler); handlers.push([event, handler]);
  }
  const observer = new MutationObserver(snapshot);
  observer.observe(document.querySelector('[data-mines-game]').parentElement, { subtree: true, attributes: true, childList: true });
  // Portaled game result dialogs are outside the main gameplay container.
  const dialogObserver = new MutationObserver(snapshot);
  dialogObserver.observe(document.body, { childList: true, subtree: true });
  const timer = setInterval(() => {
    if (!latest) return;
    const t = api.now(), previous = samples.at(-1);
    const dt = previous ? (t - previous.t_ms) / 1000 : null;
    if (dt !== null && dt <= 0) return;
    const vx = dt ? (latest.x - previous.x) / dt : null;
    const vy = dt ? (latest.y - previous.y) / dt : null;
    const speed = dt ? Math.hypot(vx, vy) : null;
    const acceleration = dt && previous.speed_px_s !== null ? (speed - previous.speed_px_s) / dt : null;
    samples.push({ event: 'sample', t_ms: t, ...latest, vx_px_s: vx, vy_px_s: vy, speed_px_s: speed,
      acceleration_px_s2: acceleration, jerk_px_s3: dt && acceleration !== null && previous.acceleration_px_s2 !== null ? (acceleration - previous.acceleration_px_s2) / dt : null,
      angle_rad: dt ? Math.atan2(vy, vx) : null });
  }, sampleMs);
  api.log('session_start'); snapshot();
  api.finish = () => {
    snapshot(); api.log('session_end'); clearInterval(timer); observer.disconnect(); dialogObserver.disconnect();
    document.removeEventListener('pointermove', move); document.removeEventListener('mouseleave', clear); window.removeEventListener('blur', clear);
    for (const [event, handler] of handlers) document.removeEventListener(event, handler);
    return { actions, samples, duration_ms: api.now() };
  };
}

/** Derive game events from observed DOM snapshots, never hidden bomb locations. */
export function normalizeActions(recorded) {
  const actions = [];
  let previous = null;
  for (const row of recorded) {
    actions.push(row);
    if (row.event !== 'snapshot') continue;
    const state = row.state;
    const derived = (event, fields) => actions.push({ t_ms: row.t_ms, round: row.round, event, ...fields });
    if (state.round_status === 'playing' && previous?.round_status !== 'playing') {
      derived('round_started', { grid_size: state.grid_size, mines: state.mines, bet: state.bet,
        balance: state.balance, balance_before: state.balance + state.bet });
    }
    const priorTiles = new Set(previous?.round_status === 'playing' ? previous.revealed.map((tile) => tile.tile) : []);
    if (previous?.round_status === 'playing') {
      for (const tile of state.revealed.filter((tile) => !priorTiles.has(tile.tile))) {
        derived('tile_revealed', { ...tile, diamonds_found: state.revealed.filter((tile) => tile.outcome === 'diamond').length });
      }
      if (state.round_status !== 'playing') derived('round_ended', { status: state.round_status,
        diamonds_found: state.revealed.filter((tile) => tile.outcome === 'diamond').length,
        bet: state.bet, balance: state.balance });
    }
    previous = state;
  }
  return actions.map((row, index) => ({ ...row, event_id: index + 1 }));
}

export async function recordSession(browser, { account, replacement, sessionId, seed, visitIndex,
  baseline, rounds, sampleMs, siteUrl, startMs, previousStartMs, timingAnomaly,
  startingActor = account, handoffMode = replacement ? 'mid_round' : 'none',
  handoffRound = null, handoffAfterSelections = null, previousActorId = null, shouldStop = () => false }) {
  const checkStop = () => { if (shouldStop()) throw new Error('Capture interrupted; current session will be re-recorded on resume'); };
  const rng = createRng(seed);
  let actor = startingActor, currentPoint = { x: 600, y: 500 }, changed = false;
  const policies = new Map();
  const policy = () => {
    if (!policies.has(actor.persona_id)) policies.set(actor.persona_id, createBehaviorPolicy(actor, `${seed}:${actor.persona_id}:behavior`));
    return policies.get(actor.persona_id);
  };
  const labels = [], viewport = { width: 1440, height: 1100 };
  const page = await browser.newPage();
  await page.setViewport(viewport);
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  // Only this isolated automation page gets mock telemetry responses. The real
  // app retains its verification gate; no fake accounts reach Flask or FL.
  await page.setRequestInterception(true);
  page.on('request', (request) => {
    const url = new URL(request.url());
    if (url.origin === new URL(siteUrl).origin && url.pathname.startsWith('/api/')) {
      const body = url.pathname === '/api/session/start'
        ? { user_id: `synthetic-${sessionId}`, hmac_secret: 'synthetic-browser-only' } : { message: 'pass' };
      void request.respond({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
    } else void request.continue();
  });
  await page.evaluateOnNewDocument(() => { sessionStorage.setItem('safebet-verification-session', 'synthetic-browser-only'); });
  try {
    await page.goto(new URL('/mines', siteUrl).href, { waitUntil: 'networkidle0' });
    await page.waitForSelector('[data-mines-game]');
    // Persona-specific fixed preference, chosen once rather than every round.
    const grid = account.preferred_grid_size ?? [25, 36, 49, 64][Number(account.persona_id.split('_')[1]) % 4];
    const waitTime = async (factor = 1, phase = 'decision') => {
      const pause = phase === 'between_rounds' ? policy().betweenRoundPause() : policy().decisionPause();
      await wait(pause.duration_ms * factor);
      checkStop();
    };
    async function box(selector) {
      return page.$eval(selector, (element) => {
        const r = element.getBoundingClientRect();
        return { x: r.x, y: r.y, width: r.width, height: r.height };
      });
    }
    async function move(destination) {
      const route = motionRoute(currentPoint, destination, actor.path_spread_px, rng);
      const total = route.slice(1).reduce((sum, p, i) => sum + Math.hypot(p.x - route[i].x, p.y - route[i].y), 0);
      const duration = Math.max(180, total / (actor.mouse_speed_px_s * policy().speedMultiplier) * 1000);
      const began = performance.now();
      let last = -1;
      while (last < route.length - 1) {
        checkStop();
        const u = clamp((performance.now() - began) / duration, 0, 1);
        const eased = 10 * u ** 3 - 15 * u ** 4 + 6 * u ** 5;
        const index = Math.min(route.length - 1, Math.floor(eased * (route.length - 1)));
        if (index > last) { await page.mouse.move(route[index].x, route[index].y); last = index; }
        if (u < 1) await wait(16);
      }
      currentPoint = destination;
    }
    async function click(selector, destination) {
      const target = await box(selector);
      await move(destination ?? { x: target.x + target.width * rng.uniform(.3, .7), y: target.y + target.height * rng.uniform(.3, .7) });
      await page.mouse.down(); await wait(clamp(rng.normal(actor.click_hold_ms, 15), 30, 200)); await page.mouse.up();
      await wait(60);
    }
    await click(`[data-mines-action="grid-size"][data-grid-size="${grid}"]`);
    const gameBox = await box('[data-mines-game]'), boardBox = await box('[data-mines-board]');
    const betBox = await box('#bet-amount');
    const playBox = await box('[data-mines-action="place-bet"]');
    await move({ x: boardBox.x + boardBox.width / 2, y: boardBox.y + boardBox.height / 2 });
    await page.evaluate(installRecorder, { sampleMs });
    // Initialize a real pointermove after recorder installation.
    await page.mouse.move(currentPoint.x + 1, currentPoint.y); currentPoint.x += 1;
    const now = () => page.evaluate(() => window.__minesRecorder.now());
    const actorStart = async () => labels.push({ event: 'operator_start', t_ms: changed ? await now() : 0,
      actor_persona_id: actor.persona_id, under_19: actor.age < 19, operator_changed: actor.persona_id !== account.persona_id });
    await actorStart();
    const switchRound = handoffRound ?? (rounds === 1 ? 0 : rng.int(1, Math.max(1, rounds - 2)));
    const switchSelection = handoffAfterSelections ?? (rounds === 1 ? 0 : rng.int(0, 2));
    const switchActor = async () => { actor = replacement; changed = true; await actorStart(); };
    let selections = 0, misclicks = 0;
    const state = () => page.$eval('[data-mines-game]', (game) => ({ status: game.dataset.roundStatus,
      balance: Number(game.dataset.balance), diamonds: Number(game.dataset.diamondsFound) }));
    for (let round = 0; round < rounds; round += 1) {
      checkStop();
      await page.evaluate((round) => { window.__minesRecorder.round = round; }, round);
      if (replacement && !changed && handoffMode === 'between_rounds' && round === switchRound) await switchActor();
      if (await page.$('[data-mines-dialog]')) await click('[data-mines-action="view-board"]');
      if ((await state()).balance < .01) await click('[data-mines-action="reset-balance"]');
      const balance = (await state()).balance;
      const bet = Math.max(.01, Math.min(balance, Math.round(balance * actor.bet_fraction * policy().betMultiplier * Math.exp(rng.normal(0, actor.bet_variability)) * 100) / 100));
      await waitTime(); await click('#bet-amount');
      await page.keyboard.down('Control'); await page.keyboard.press('A'); await page.keyboard.up('Control');
      await page.keyboard.press('Backspace');
      await page.keyboard.type(bet.toFixed(2), { delay: policy().typingDelayMs() });
      await waitTime(.5);
      await click('[data-mines-action="place-bet"]');
      let trials = 0;
      while ((await state()).status === 'playing') {
        if (replacement && !changed && handoffMode === 'mid_round' && round >= switchRound && (round > switchRound || trials >= switchSelection)) {
          await switchActor();
        }
        await waitTime();
        const current = await state();
        if (current.diamonds > 0) {
          const keep = rng() < actor.continue_probability;
          await page.evaluate((choice) => window.__minesRecorder.log('decision', { choice }), keep ? 'continue' : 'cashout');
          if (!keep) { await click('[data-mines-action="cash-out"]'); break; }
        }
        const tiles = await page.$$eval('[data-mines-tile][data-revealed="false"]', (nodes) => nodes.map((tile) => tile.dataset.minesTile));
        const intended = rng.pick(tiles), selector = `[data-mines-tile="${intended}"]`;
        const tile = await box(selector); selections += 1; trials += 1;
        if (rng() < actor.misclick_probability) {
          await click(selector, { x: tile.x - 3, y: tile.y + tile.height / 2 });
          labels.push({ event: 'selection_trial', t_ms: await now(), intended_target: `tile_${intended}`, misclick: true });
          misclicks += 1; await waitTime(.4);
        }
        // Correct the same intended selection. A normal bomb loss is never a misclick.
        await click(selector);
        labels.push({ event: 'selection_trial', t_ms: await now(), intended_target: `tile_${intended}`, misclick: false });
      }
      await waitTime(1, 'between_rounds');
    }
    if (errors.length) throw new Error(`Website error: ${errors.join('; ')}`);
    await wait(300);
    const recorded = await page.evaluate(() => window.__minesRecorder.finish());
    const actions = normalizeActions(recorded.actions);
    const incoming = startingActor.persona_id !== account.persona_id ? startingActor : changed ? replacement : null;
    const kind = !incoming ? 'none' : (incoming.age < 19) === (account.age < 19) ? 'same_age_group' : 'cross_age_group';
    const handoffTime = startingActor.persona_id !== account.persona_id ? 0
      : labels.find((row) => row.event === 'operator_start' && row.operator_changed)?.t_ms ?? null;
    return {
      samples: recorded.samples, actions, labels,
      metadata: { session_id: sessionId, account_persona_id: account.persona_id, split: account.split,
        synthetic: true, source: 'ghost-cursor-browser-recording', seed, visit_index: visitIndex, baseline,
        started_at: new Date(startMs).toISOString(), start_ms: startMs,
        recorded_at: new Date().toISOString(), calendar_is_simulated: true,
        starting_actor_persona_id: startingActor.persona_id, ending_actor_persona_id: actor.persona_id,
        previous_actor_persona_id: previousActorId,
        boundary_operator_changed: previousActorId !== null && previousActorId !== startingActor.persona_id,
        handoff_mode: handoffMode, planned_rounds: rounds,
        previous_session_gap_ms: previousStartMs === null ? null : startMs - previousStartMs,
        viewport, layout: { game: gameBox, board: boardBox, bet: betBox, play: playBox, cashout: playBox },
        cursor_coordinate_space: 'recorded_viewport', preferred_grid_size: grid,
        duration_ms: recorded.duration_ms, rounds, sample_interval_ms: sampleMs, sample_count: recorded.samples.length,
        click_count: actions.filter((row) => row.event === 'click').length, selection_trial_count: selections, misclick_trial_count: misclicks },
      truth: { session_id: sessionId, account_persona_id: account.persona_id, account_under_19: account.age < 19,
        replacement_persona_id: incoming?.persona_id ?? null, handoff: incoming !== null,
        handoff_ms: handoffTime, handoff_mode: handoffMode,
        boundary_operator_changed: previousActorId !== null && previousActorId !== startingActor.persona_id,
        handoff_kind: kind, timing_anomaly: timingAnomaly },
    };
  } finally { await page.close(); }
}
