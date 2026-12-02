import { path as ghostPath } from 'ghost-cursor';
import { createRng } from './personas.mjs';

const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
const rounded = (n) => Math.round(n * 1000) / 1000;
const smooth = (t) => 10 * t ** 3 - 15 * t ** 4 + 6 * t ** 5;

/** Schematic Mines-only canvas. These are simulation coordinates, not a DOM capture. */
export function minesLayout(width = 1440, height = 1000) {
  const game = { x: 32, y: 128, width: width - 64, height: height - 160 };
  const side = Math.min(650, height - 200, width - 480);
  const board = { x: 440, y: 160, width: side, height: side };
  return {
    game, board,
    bet: { x: 70, y: 200, width: 280, height: 44 },
    play: { x: 70, y: 570, width: 280, height: 44 },
    cashout: { x: 70, y: 570, width: 280, height: 44 },
    dismiss: { x: 170, y: 440, width: 180, height: 44 },
  };
}

export function tileBox(layout, index, gridSize) {
  const columns = Math.sqrt(gridSize);
  const gap = 8;
  const padding = 20;
  const side = (layout.board.width - 2 * padding - gap * (columns - 1)) / columns;
  return {
    x: layout.board.x + padding + (index % columns) * (side + gap),
    y: layout.board.y + padding + Math.floor(index / columns) * (side + gap),
    width: side, height: side,
  };
}

function inside(point, box) {
  return point.x >= box.x && point.x <= box.x + box.width &&
    point.y >= box.y && point.y <= box.y + box.height;
}

/** Use ghost-cursor's seeded Bezier path; assign an explicit simulated clock. */
export function motionRoute(start, end, spread, rng) {
  const originalRandom = Math.random;
  try {
    Math.random = rng;
    return ghostPath(start, end, { spreadOverride: spread, moveSpeed: 1 });
  } finally {
    Math.random = originalRandom;
  }
}

function routeInterpolator(route) {
  const lengths = [0];
  for (let i = 1; i < route.length; i += 1) {
    lengths.push(lengths.at(-1) + Math.hypot(route[i].x - route[i - 1].x, route[i].y - route[i - 1].y));
  }
  const length = lengths.at(-1);
  return { length, at(progress) {
    const distance = smooth(clamp(progress, 0, 1)) * length;
    let i = 1;
    while (i < lengths.length - 1 && lengths[i] < distance) i += 1;
    const fraction = (distance - lengths[i - 1]) / (lengths[i] - lengths[i - 1] || 1);
    return { x: route[i - 1].x + fraction * (route[i].x - route[i - 1].x),
      y: route[i - 1].y + fraction * (route[i].y - route[i - 1].y) };
  } };
}

function shuffle(values, rng) {
  for (let i = values.length - 1; i > 0; i -= 1) {
    const j = rng.int(0, i);
    [values[i], values[j]] = [values[j], values[i]];
  }
  return values;
}

/** Offline Mines play with no privileged knowledge when selecting a tile. */
export function simulateSession({ account, replacement = null, sessionId, seed, startMs,
  visitIndex, rounds = 6, sampleMs = 20, baseline = false, previousStartMs = null,
  timingAnomaly = false }) {
  const rng = createRng(seed);
  const viewport = { width: rng.pick([1280, 1440, 1600, 1920]), height: rng.pick([900, 1000, 1080]) };
  const layout = minesLayout(viewport.width, viewport.height);
  const samples = [];
  const actions = [];
  const labels = [];
  let actor = account;
  let t = 0;
  let nextSample = 0;
  let point = { x: layout.board.x + layout.board.width / 2, y: layout.board.y + layout.board.height / 2 };
  let eventIndex = 0;
  let roundIndex = 0;
  let balance = 1000;
  let clicks = 0;
  let selections = 0;
  let misclicks = 0;
  let changed = false;
  const switchRound = replacement ? rng.int(1, Math.max(1, rounds - 2)) : null;
  const switchSelection = rng.int(0, 2);
  const drift = Math.exp(rng.normal(0, account.within_person_jitter));

  function operatorStart() {
    labels.push({ event: 'operator_start', t_ms: rounded(t), actor_persona_id: actor.persona_id,
      under_19: actor.age < 19, operator_changed: actor.persona_id !== account.persona_id });
  }
  operatorStart();

  function log(event, fields = {}) {
    const item = { event_id: ++eventIndex, t_ms: rounded(t), event, round: roundIndex, ...fields };
    actions.push(item);
    return item;
  }
  function advance(duration, interpolate = () => point) {
    const beginning = t;
    const end = t + Math.max(1, duration);
    while (nextSample <= end) {
      const candidate = interpolate((nextSample - beginning) / (end - beginning));
      const x = clamp(candidate.x, layout.game.x, layout.game.x + layout.game.width);
      const y = clamp(candidate.y, layout.game.y, layout.game.y + layout.game.height);
      const previous = samples.at(-1);
      const dt = sampleMs / 1000;
      const vx = previous ? (rounded(x) - previous.x) / dt : null;
      const vy = previous ? (rounded(y) - previous.y) / dt : null;
      const speed = previous ? Math.hypot(vx, vy) : null;
      const acceleration = previous?.speed_px_s == null ? null : (speed - previous.speed_px_s) / dt;
      samples.push({ event: 'sample', t_ms: nextSample, x: rounded(x), y: rounded(y),
        vx_px_s: vx, vy_px_s: vy, speed_px_s: speed, acceleration_px_s2: acceleration,
        jerk_px_s3: previous?.acceleration_px_s2 == null || acceleration === null ? null : (acceleration - previous.acceleration_px_s2) / dt,
        angle_rad: previous ? Math.atan2(vy, vx) : null });
      nextSample += sampleMs;
    }
    point = interpolate(1);
    point = { x: clamp(point.x, layout.game.x, layout.game.x + layout.game.width),
      y: clamp(point.y, layout.game.y, layout.game.y + layout.game.height) };
    t = end;
  }
  function pause(factor = 1) {
    advance(clamp(actor.think_ms * drift * Math.exp(rng.normal(0, 0.28)) * factor, 100, 8000));
  }
  function move(destination) {
    const interpolation = routeInterpolator(motionRoute(point, destination, actor.path_spread_px, rng));
    const duration = Math.max(100, interpolation.length / (actor.mouse_speed_px_s * drift) * 1000 * Math.exp(rng.normal(0, 0.12)));
    advance(duration, interpolation.at);
  }
  function randomPoint(box) {
    return { x: rng.uniform(box.x + box.width * 0.2, box.x + box.width * 0.8),
      y: rng.uniform(box.y + box.height * 0.2, box.y + box.height * 0.8) };
  }
  function clickAt(destination, target) {
    move(destination);
    log('pointerdown', { x: rounded(point.x), y: rounded(point.y), target });
    advance(clamp(rng.normal(actor.click_hold_ms, 15), 25, 250));
    log('pointerup', { x: rounded(point.x), y: rounded(point.y), target });
    const event = log('click', { x: rounded(point.x), y: rounded(point.y), target });
    clicks += 1;
    return event;
  }
  function clickControl(key) {
    pause(0.5);
    clickAt(randomPoint(layout[key]), key);
  }
  log('session_start');
  for (roundIndex = 0; roundIndex < rounds; roundIndex += 1) {
    pause(1.2);
    // A synthetic demo wallet is replenished only between rounds if exhausted.
    if (balance < 0.01) { balance = 1000; log('demo_balance_reset', { balance }); }
    const gridSize = rng.pick([25, 36, 49, 64]);
    const mines = rng.int(1, Math.max(2, Math.floor(Math.sqrt(gridSize))));
    const bet = Math.max(0.01, Math.min(balance, Math.round(balance * actor.bet_fraction * Math.exp(rng.normal(0, actor.bet_variability)) * 100) / 100));
    clickControl('bet');
    log('bet_changed', { bet });
    // Grid/mines settings and results are semantic game events in this simulator.
    log('settings_changed', { grid_size: gridSize, mines });
    clickControl('play');
    const before = balance;
    balance = Math.round((balance - bet) * 100) / 100;
    const bombs = new Set(shuffle(Array.from({ length: gridSize }, (_, i) => i), rng).slice(0, mines));
    labels.push({ event: 'round_layout', t_ms: rounded(t), round: roundIndex, bombs: [...bombs] });
    log('round_started', { grid_size: gridSize, mines, bet, balance_before: before, balance });
    const revealed = new Set();
    let status = 'playing';
    let safe = 0;
    let trials = 0;
    const multiplier = () => {
      let value = 1;
      for (let i = 0; i < safe; i += 1) value *= (gridSize - i) / (gridSize - mines - i);
      return value;
    };
    while (status === 'playing') {
      if (replacement && !changed && roundIndex >= switchRound && (roundIndex > switchRound || trials >= switchSelection)) {
        pause(2);
        actor = replacement;
        changed = true;
        operatorStart();
      }
      pause();
      if (safe > 0) {
        const keepPlaying = rng() < actor.continue_probability;
        log('decision', { choice: keepPlaying ? 'continue' : 'cashout', diamonds_found: safe, bet });
        if (!keepPlaying) {
          clickControl('cashout');
          balance = Math.round((balance + bet * multiplier()) * 100) / 100;
          status = 'cashed-out';
          break;
        }
      }
      // Uniform choice among unrevealed tiles, never among "safe" tiles.
      const intended = rng.pick(Array.from({ length: gridSize }, (_, i) => i).filter((i) => !revealed.has(i)));
      const intendedBox = tileBox(layout, intended, gridSize);
      selections += 1;
      trials += 1;
      if (rng() < actor.misclick_probability) {
        // One selection trial may contain a miss and a correction. The cited
        // study's per-trial error rate is not a per-mouse-sample probability.
        const missPoint = { x: intendedBox.x - 3, y: intendedBox.y + intendedBox.height / 2 };
        const hit = Array.from({ length: gridSize }, (_, i) => i).find((i) => inside(missPoint, tileBox(layout, i, gridSize)));
        const miss = clickAt(missPoint, hit === undefined ? 'board_gap' : `tile_${hit}`);
        labels.push({ event: 'selection_trial', t_ms: rounded(t), event_id: miss.event_id,
          intended_target: `tile_${intended}`, misclick: true });
        misclicks += 1;
        pause(0.45);
      }
      const click = clickAt(randomPoint(intendedBox), `tile_${intended}`);
      labels.push({ event: 'selection_trial', t_ms: rounded(t), event_id: click.event_id,
        intended_target: `tile_${intended}`, misclick: false });
      revealed.add(intended);
      if (bombs.has(intended)) status = 'lost';
      else { safe += 1; if (safe === gridSize - mines) status = 'won'; }
      log('tile_revealed', { tile: intended, outcome: bombs.has(intended) ? 'bomb' : 'diamond', diamonds_found: safe });
    }
    if (status === 'won') balance = Math.round((balance + bet * multiplier()) * 100) / 100;
    log('round_ended', { status, diamonds_found: safe, bet, balance });
    if (status === 'lost' || status === 'won') { pause(1.3); clickControl('dismiss'); }
    pause(1.5);
  }
  advance(500);
  log('session_end', { balance });
  return {
    metadata: { session_id: sessionId, account_persona_id: account.persona_id, split: account.split,
      synthetic: true, source: 'ghost-cursor-mines-simulator', seed, visit_index: visitIndex,
      baseline, started_at: new Date(startMs).toISOString(), start_ms: startMs,
      previous_session_gap_ms: previousStartMs === null ? null : startMs - previousStartMs,
      viewport, layout, duration_ms: rounded(t), rounds, sample_interval_ms: sampleMs,
      sample_count: samples.length, click_count: clicks, selection_trial_count: selections,
      misclick_trial_count: misclicks },
    samples, actions, labels,
    truth: { session_id: sessionId, account_persona_id: account.persona_id,
      account_under_19: account.age < 19, replacement_persona_id: changed ? replacement.persona_id : null,
      handoff: changed, handoff_ms: labels.find((row) => row.event === 'operator_start' && row.operator_changed)?.t_ms ?? null,
      handoff_kind: !changed ? 'none' : (actor.age < 19) === (account.age < 19) ? 'same_age_group' : 'cross_age_group',
      timing_anomaly: timingAnomaly },
  };
}
