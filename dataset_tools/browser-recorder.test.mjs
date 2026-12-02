import { test } from 'node:test';
import assert from 'node:assert/strict';
import { normalizeActions } from './browser-recorder.mjs';
import { replayFrame } from '../frontend_ui/src/mines-replay-model.ts';

const state = { balance: 1000, round_status: 'idle', grid_size: 36, mines: 3, bet: 10, bet_input: '10', dialog_open: false, revealed: [] };
test('recorded typing and visible snapshots drive replay without hidden bomb data', () => {
  const rows = [
    { t_ms: 0, round: 0, event: 'snapshot', state },
    { t_ms: 10, round: 0, event: 'input', target: 'bet-amount', value: '' },
    { t_ms: 20, round: 0, event: 'input', target: 'bet-amount', value: '2' },
    { t_ms: 30, round: 0, event: 'input', target: 'bet-amount', value: '25' },
    { t_ms: 40, round: 0, event: 'snapshot', state: { ...state, bet_input: '25', balance: 975, bet: 25, round_status: 'playing' } },
    { t_ms: 50, round: 0, event: 'snapshot', state: { ...state, bet_input: '25', balance: 975, bet: 25, round_status: 'lost', dialog_open: true, revealed: [{ tile: 2, outcome: 'bomb' }] } },
  ];
  const normalized = normalizeActions(rows);
  assert.equal(replayFrame(normalized, 25).betAmount, '2');
  assert.equal(normalized.filter((row) => row.event === 'round_started').length, 1);
  assert.equal(normalized.filter((row) => row.event === 'round_ended').length, 1);
  const frame = replayFrame(normalized, 55);
  assert.equal(frame.game.balance, 975);
  assert.equal(frame.game.resultOpen, true);
  assert.deepEqual([...frame.game.round.bombs], [2]);
});
