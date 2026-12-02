import { test } from 'node:test';
import assert from 'node:assert/strict';
import { replayFrame, sampleAt } from '../frontend_ui/src/mines-replay-model.ts';

const actions = [
  { t_ms: 0, event: 'settings_changed', grid_size: 36, mines: 2 },
  { t_ms: 10, event: 'bet_changed', bet: 20 },
  { t_ms: 20, event: 'round_started', grid_size: 36, mines: 2, bet: 20, balance: 980 },
  { t_ms: 30, event: 'tile_revealed', tile: 5, outcome: 'diamond' },
  { t_ms: 40, event: 'tile_revealed', tile: 7, outcome: 'bomb' },
  { t_ms: 40, event: 'round_ended', status: 'lost', balance: 980 },
];

test('replay uses recorded state and never reveals future outcomes', () => {
  const before = replayFrame(actions, 25);
  assert.equal(before.gridSize, 36);
  assert.equal(before.game.balance, 980);
  assert.deepEqual([...before.game.round.revealed], []);
  assert.deepEqual([...before.game.round.bombs], []);
  const after = replayFrame(actions, 45);
  assert.equal(after.game.round.status, 'lost');
  assert.deepEqual([...after.game.round.bombs], [7]);
  // Scrubbing backwards reconstructs state rather than retaining later reveals.
  assert.deepEqual([...replayFrame(actions, 35).game.round.revealed], [5]);
  assert.equal(replayFrame(actions, 0).game.round, null);
});

test('sample lookup keeps stationary points and never reads future samples', () => {
  const samples = [{ t_ms: 0, x: 1, y: 2 }, { t_ms: 20, x: 1, y: 2 }, { t_ms: 40, x: 3, y: 4 }];
  assert.equal(sampleAt(samples, 39), samples[1]);
  assert.equal(sampleAt(samples, 40), samples[2]);
});

test('partial cash-out snapshots do not turn unrecorded tiles into diamonds', () => {
  const snapshot = { t_ms: 0, event: 'snapshot', round: 0, state: {
    balance: 994.9, round_status: 'cashed-out', grid_size: 36, mines: 3, bet: 18.78,
    bet_input: '18.78', dialog_open: false, revealed: [{ tile: 35, outcome: 'diamond' }],
  } };
  const frame = replayFrame([snapshot], 1);
  assert.deepEqual([...frame.game.round.knownTiles], [35]);
  assert.equal(frame.game.round.mines, 3);
  assert.equal(frame.game.balance, 994.9);
});

test('complete recorded boards preserve both bombs and diamonds after cashout', () => {
  const visible = Array.from({ length: 36 }, (_, tile) => ({ tile, outcome: tile < 3 ? 'bomb' : 'diamond' }));
  const snapshot = { t_ms: 0, event: 'snapshot', round: 0, state: {
    balance: 994.9, round_status: 'cashed-out', grid_size: 36, mines: 3, bet: 18.78,
    bet_input: '18.78', dialog_open: false, revealed: [{ tile: 35, outcome: 'diamond' }], visible_tiles: visible,
  } };
  const frame = replayFrame([snapshot], 1);
  assert.equal(frame.game.round.knownTiles.size, 36);
  assert.equal(frame.game.round.bombs.size, 3);
  assert.equal(frame.game.round.revealed.size, 1);
});
