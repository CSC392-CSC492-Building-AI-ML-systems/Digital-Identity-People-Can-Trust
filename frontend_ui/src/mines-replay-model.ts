import type { Game, Round } from './mines-game';

export type Box = { x: number; y: number; width: number; height: number };
export type ReplaySample = { t_ms: number; x: number; y: number; speed_px_s?: number | null };
export type ReplayAction = { event: string; t_ms: number; round: number; target?: string;
  x?: number; y?: number; tile?: number; outcome?: string; status?: Round['status'];
  bet?: number; balance?: number; grid_size?: number; mines?: number; value?: string;
  state?: { balance: number; round_status: Round['status'] | 'idle'; grid_size: number;
    mines: number; bet: number; bet_input: string; dialog_open: boolean;
    revealed: { tile: number; outcome: string }[]; visible_tiles?: { tile: number; outcome: string }[] } };
export type ReplayOperator = { event: string; t_ms: number; actor_persona_id?: string;
  under_19?: boolean; operator_changed?: boolean };
export type ReplaySession = { session_id: string; account_persona_id: string; visit_index: number;
  baseline: boolean; duration_ms: number; viewport: { width: number; height: number };
  layout: Record<string, Box>; source?: string; cursor_coordinate_space?: string;
  boundary_operator_changed?: boolean; handoff_mode?: string; rounds?: number };
export type ReplayData = { session: ReplaySession; samples: ReplaySample[]; actions: ReplayAction[]; labels: ReplayOperator[] };

export function parseJsonl<T>(text: string): T[] {
  return text.split(/\r?\n/).filter((line) => line.trim()).map((line) => JSON.parse(line) as T);
}

export function replayFrame(actions: ReplayAction[], elapsed: number) {
  let game: Game = { balance: 1000, round: null, resultOpen: false };
  let gridSize = 25, mineCount = 3, betAmount = '10';
  for (const action of actions) {
    if (action.t_ms > elapsed) break;
    if (action.event === 'snapshot' && action.state) {
      const state = action.state;
      gridSize = state.grid_size; mineCount = state.mines; betAmount = state.bet_input;
      game = { balance: state.balance, resultOpen: state.dialog_open,
        round: state.round_status === 'idle' ? null : { size: state.grid_size, mines: state.mines,
          bet: state.bet, status: state.round_status,
          revealed: new Set(state.revealed.map((tile) => tile.tile)),
          knownTiles: new Set([...(state.visible_tiles ?? []), ...state.revealed].map((tile) => tile.tile)),
          bombs: new Set((state.visible_tiles ?? state.revealed).filter((tile) => tile.outcome === 'bomb').map((tile) => tile.tile)) } };
    } else if (action.event === 'input' && action.target === 'bet-amount' && action.value !== undefined) {
      betAmount = action.value;
    } else if (action.event === 'settings_changed') {
      gridSize = action.grid_size ?? gridSize; mineCount = action.mines ?? mineCount;
    } else if (action.event === 'bet_changed') betAmount = String(action.bet);
    else if (action.event === 'demo_balance_reset') game.balance = action.balance ?? 1000;
    else if (action.event === 'round_started') {
      gridSize = action.grid_size!; mineCount = action.mines!; betAmount = String(action.bet);
      game = { balance: action.balance!, resultOpen: false, round: { size: gridSize, mines: mineCount,
        bet: action.bet!, bombs: new Set(), revealed: new Set(), knownTiles: new Set(), status: 'playing' } };
    } else if (action.event === 'tile_revealed' && game.round) {
      game.round.revealed.add(action.tile!);
      game.round.knownTiles?.add(action.tile!);
      if (action.outcome === 'bomb') game.round.bombs.add(action.tile!);
    } else if (action.event === 'round_ended' && game.round) {
      game.round.status = action.status!; game.balance = action.balance!;
    }
  }
  return { game, gridSize, mineCount, betAmount };
}

export function sampleAt(samples: ReplaySample[], elapsed: number) {
  let lo = 0, hi = samples.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (samples[mid].t_ms <= elapsed) lo = mid + 1; else hi = mid;
  }
  return samples[Math.max(0, lo - 1)];
}

export function sourceTile(session: ReplaySession, tile: number, size: number): Box {
  const board = session.layout.board;
  const columns = Math.sqrt(size), gap = 8, padding = 20;
  const side = (board.width - padding * 2 - gap * (columns - 1)) / columns;
  return { x: board.x + padding + (tile % columns) * (side + gap),
    y: board.y + padding + Math.floor(tile / columns) * (side + gap), width: side, height: side };
}
