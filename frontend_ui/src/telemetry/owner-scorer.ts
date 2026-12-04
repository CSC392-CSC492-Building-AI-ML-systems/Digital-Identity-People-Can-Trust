import type { OwnerAction } from './owner-telemetry.ts';

// Keep the feature transforms and scoring constants in sync with
// modelVF/inference/owner_profile.py, which also scores the offline benchmark.
const APPROACH_TARGETS = ['tile', 'bet-amount', 'place-bet', 'cash-out', 'play-again'] as const;
type Channel = 'hold' | 'wager' | `approach_${(typeof APPROACH_TARGETS)[number]}`;
const APPROACH_CHANNELS = new Map<string, Channel>(APPROACH_TARGETS.map(target => [target, `approach_${target}`]));
const CHANNELS = new Set<string>(['hold', 'wager', ...APPROACH_CHANNELS.values()]);
const SPREAD_SCALE = 1.4826;
const SHRINK_SAMPLES = 5;
const MIN_POP_SPREAD = 0.10;
const MIN_SPREAD_SHARE = 0.65;
const DECAY = 0.95;
const ALLOWANCE = 0.10;
const ADVANTAGE_CAP = 3;

export type Measurement = [channel: Channel, value: number];
type ChannelStats = [center: number, spread: number, count: number];
export type OwnerProfile = Partial<Record<Channel, ChannelStats>>;

export function isMeasurement(value: unknown): value is Measurement {
    return Array.isArray(value) && value.length === 2 && CHANNELS.has(value[0]) && Number.isFinite(value[1]);
}

export function isOwnerProfile(value: unknown): value is OwnerProfile {
    if (value === null || typeof value !== 'object' || Array.isArray(value)) return false;
    const entries = Object.entries(value);
    return entries.length > 0 && entries.every(([channel, stats]) => CHANNELS.has(channel)
        && Array.isArray(stats) && stats.length === 3 && stats.every(Number.isFinite)
        && stats[1] >= 0 && Number.isSafeInteger(stats[2]) && stats[2] > 0);
}

export function toMeasurements(action: OwnerAction): Measurement[] {
    if ('bet' in action) {
        const { bet, balance } = action;
        return Number.isFinite(bet) && Number.isFinite(balance) && bet > 0 && bet <= balance
            ? [['wager', Math.log(bet / balance)]] : [];
    }

    const result: Measurement[] = [];
    const target = action.target.startsWith('tile_') ? 'tile' : action.target;
    const approach = APPROACH_CHANNELS.get(target);
    if (approach && action.approach_ms !== null && Number.isFinite(action.approach_ms) && action.approach_ms > 0) {
        result.push([approach, Math.log(action.approach_ms)]);
    }
    if (action.hold_ms !== null && Number.isFinite(action.hold_ms) && action.hold_ms > 0) {
        result.push(['hold', Math.log(action.hold_ms)]);
    }
    return result;
}

function median(values: number[]): number {
    const sorted = [...values].sort((a, b) => a - b);
    return (sorted[Math.floor((sorted.length - 1) / 2)] + sorted[Math.floor(sorted.length / 2)]) / 2;
}

export function buildProfile(measurements: Measurement[]): OwnerProfile {
    const samples = new Map<Channel, number[]>();
    for (const [channel, value] of measurements) {
        const values = samples.get(channel);
        if (values) values.push(value);
        else samples.set(channel, [value]);
    }
    const profile: OwnerProfile = {};
    for (const [channel, values] of samples) {
        const center = median(values);
        const spread = SPREAD_SCALE * median(values.map(value => Math.abs(value - center)));
        profile[channel] = [center, spread, values.length];
    }
    return profile;
}

export class OwnerScorer {
    private readonly channels = new Map<Channel, [center: number, spread: number][]>();
    private readonly evidence: number[];
    score = 0;

    private readonly threshold: number;

    constructor(owner: OwnerProfile, population: OwnerProfile[], threshold: number) {
        this.threshold = threshold;
        this.evidence = population.map(() => 0);
        for (const channel of Object.keys(owner) as Channel[]) {
            const observed = population.flatMap(profile => profile[channel] ? [profile[channel]] : []);
            if (!observed.length) continue;
            const center = median(observed.map(stats => stats[0]));
            const spread = Math.max(MIN_POP_SPREAD, median(observed.map(stats => stats[1])));
            this.channels.set(channel, [owner, ...population].map(profile => {
                const [mean, scale, count] = profile[channel] ?? [center, spread, 0];
                const weight = count / (count + SHRINK_SAMPLES);
                return [weight * mean + (1 - weight) * center,
                    Math.max(MIN_SPREAD_SHARE * spread, weight * scale + (1 - weight) * spread)];
            }));
        }
    }

    update([channel, value]: Measurement): void {
        const comparisons = this.channels.get(channel);
        if (!comparisons) return;

        // Student-t with four degrees of freedom. The shared normalizer cancels.
        const logDensity = ([center, spread]: [number, number]) =>
            -Math.log(spread) - 2.5 * Math.log1p(((value - center) / spread) ** 2 / 4);
        const ownerDensity = logDensity(comparisons[0]);
        for (const [index, evidence] of this.evidence.entries()) {
            const advantage = Math.max(-ADVANTAGE_CAP,
                Math.min(ADVANTAGE_CAP, logDensity(comparisons[index + 1]) - ownerDensity));
            this.evidence[index] = Math.max(0, DECAY * evidence + advantage - ALLOWANCE);
        }
        const peak = Math.max(...this.evidence);
        const shiftedSum = this.evidence.reduce((sum, evidence) => sum + Math.exp(evidence - peak), 0);
        this.score = peak + Math.log(shiftedSum / this.evidence.length);
    }

    get alert(): boolean {
        return this.score > this.threshold;
    }
}
