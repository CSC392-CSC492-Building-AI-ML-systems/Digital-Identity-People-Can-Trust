/** Browser-only gameplay features matching modelVF/pre_training/gameplay_features.py. */

export const GAMEPLAY_BASELINE_SIZE = 16;
export const GAMEPLAY_WINDOW_SIZE = 8;
export const GAMEPLAY_FEATURE_NAMES = [
    'mean_log_gap_s', 'mean_bet_fraction', 'mean_click_ms', 'misclick_rate', 'mean_log_bet_fraction',
] as const;
export const GAMEPLAY_PAIR_FEATURE_NAMES = ['baseline', 'recent', 'difference'].flatMap(
    prefix => GAMEPLAY_FEATURE_NAMES.map(name => `${prefix}_${name}`),
);

type ActionFeatures = [number, number, number, number, number];
export type GameplayFeatureSample = Readonly<{ step: number; features: readonly number[] }>;
export type BetClick = { durationMs: number; misclick: boolean };

function summarize(rows: readonly ActionFeatures[]): number[] {
    return GAMEPLAY_FEATURE_NAMES.map((_, i) => rows.reduce((sum, row) => sum + row[i], 0) / rows.length);
}

/** Retains only bounded, derived measurements, not wagers, balances or raw events. */
export class GameplayTelemetryCollector {
    private baselineRows: ActionFeatures[] = [];
    private baseline: number[] | null = null;
    private recent: ActionFeatures[] = [];
    private lastBetMs: number | null = null;
    private step = -1;
    private latest: GameplayFeatureSample | null = null;

    private clearWindows(): void {
        this.baselineRows = [];
        this.baseline = null;
        this.recent = [];
        this.latest = null;
    }

    reset(): void {
        this.clearWindows();
        this.lastBetMs = null;
        this.step = -1;
    }

    getLatestSample(): GameplayFeatureSample | null {
        return this.latest;
    }

    /** Call once for each accepted bet; the first only establishes its timestamp.
     * An incomplete observation clears the windows rather than filling missing
     * features with zero or silently comparing nonconsecutive actions.
     */
    recordBet(nowMs: number, bet: number, balanceBefore: number, click: BetClick | null): GameplayFeatureSample | null {
        this.step += 1;
        const previous = this.lastBetMs;
        this.lastBetMs = Number.isFinite(nowMs) ? nowMs : null;
        const gap = previous === null ? null : (nowMs - previous) / 1000;

        if (gap === null || !Number.isFinite(gap) || gap <= 0 ||
            !Number.isFinite(bet) || !Number.isFinite(balanceBefore) || balanceBefore <= 0 ||
            bet < 0 || bet > balanceBefore || click === null ||
            !Number.isFinite(click.durationMs) || click.durationMs < 0) {
            this.clearWindows();
            return null;
        }

        const fraction = bet / balanceBefore;
        const row: ActionFeatures = [Math.log(gap), fraction, click.durationMs, Number(click.misclick), Math.log1p(100 * fraction)];
        if (this.baseline === null) {
            this.baselineRows.push(row);
            if (this.baselineRows.length === GAMEPLAY_BASELINE_SIZE) {
                this.baseline = summarize(this.baselineRows);
                this.baselineRows = [];
            }
            return null;
        }

        this.recent.push(row);
        if (this.recent.length > GAMEPLAY_WINDOW_SIZE) this.recent.shift();
        if (this.recent.length < GAMEPLAY_WINDOW_SIZE) return null;

        const recent = summarize(this.recent);
        const features = [...this.baseline, ...recent, ...recent.map((value, i) => value - this.baseline![i])];
        this.latest = Object.freeze({ step: this.step, features: Object.freeze(features) });
        return this.latest;
    }
}

type Press = { pointerId: number; target: string; startedMs: number };
type ReleasedClick = { target: string; endedMs: number; durationMs: number };

/** Track only mouse gestures aimed at explicit bet-placement buttons.
 * A release on another target is an observable missed activation, not proof
 * of user intent. Cancelled pointers and keyboard activation give no timing.
 */
export class BetClickTracker {
    private press: Press | null = null;
    private released: ReleasedClick | null = null;
    private missedAttempt = false;

    pointerDown(pointerId: number, target: string | null, timestampMs: number): void {
        this.released = null;
        this.press = target === null || !Number.isFinite(timestampMs) ? null :
            { pointerId, target, startedMs: timestampMs };
    }

    pointerUp(pointerId: number, target: string | null, timestampMs: number): void {
        const press = this.press;
        if (press === null || press.pointerId !== pointerId) return;
        this.press = null;
        const durationMs = timestampMs - press.startedMs;
        if (!Number.isFinite(durationMs) || durationMs < 0) return;
        if (target !== press.target) {
            this.missedAttempt = true;
        } else {
            this.released = { target, endedMs: timestampMs, durationMs };
        }
    }

    pointerCancel(pointerId: number): void {
        if (this.press?.pointerId === pointerId) this.press = null;
        this.released = null;
    }

    /** Associate a completed press/release with the accepted click, once only. */
    consume(target: string, timestampMs: number, mouseActivation: boolean): BetClick | null {
        const released = this.released;
        const misclick = this.missedAttempt;
        this.reset();
        const elapsed = released === null ? -1 : timestampMs - released.endedMs;
        if (!mouseActivation || released === null || released.target !== target ||
            !Number.isFinite(elapsed) || elapsed < 0 || elapsed > 1000) return null;
        return { durationMs: released.durationMs, misclick };
    }

    reset(): void {
        this.press = null;
        this.released = null;
        this.missedAttempt = false;
    }
}
