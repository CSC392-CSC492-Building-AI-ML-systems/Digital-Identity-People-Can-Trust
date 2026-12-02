/** Best-effort transport for shadow-mode scores; independent of the cursor queue. */

import type { GameplayFeatureSample } from './gameplay-telemetry.ts';

const MAX_PENDING_SAMPLES = 16;
const REQUEST_TIMEOUT_MS = 5000;
const FEATURE_COUNT = 15;

export type GameplayShadowResult = {
    step: number;
    gameplay_handoff_score: number;
    shadow_alert: boolean;
};

/** Sign the exact serialized sample, not a float string reconstructed by Flask. */
export function canonicalGameplayPayload(userId: string, payload: string): string {
    return `gameplay:v1|${userId}|${payload}`;
}

type Pending = { step: number; payload: string };

export class GameplayShadowClient {
    private pending: Pending[] = [];
    private sending = false;
    private closed = false;
    private lastStep = -1;
    private controller: AbortController | null = null;
    private readonly userId: string;
    private readonly sign: (payload: string) => string;
    private readonly onResult: (result: GameplayShadowResult) => void;
    private readonly fetchFn: typeof fetch;

    constructor(
        userId: string,
        sign: (payload: string) => string,
        onResult: (result: GameplayShadowResult) => void,
        fetchFn: typeof fetch = (input, init) => fetch(input, init),
    ) {
        this.userId = userId;
        this.sign = sign;
        this.onResult = onResult;
        this.fetchFn = fetchFn;
    }

    enqueue(sample: GameplayFeatureSample): void {
        if (this.closed || !Number.isSafeInteger(sample.step) || sample.step <= this.lastStep ||
            sample.features.length !== FEATURE_COUNT || !sample.features.every(Number.isFinite)) return;
        this.lastStep = sample.step;
        const payload = JSON.stringify({ step: sample.step, features: sample.features });
        if (this.pending.length >= MAX_PENDING_SAMPLES) this.pending.shift();
        this.pending.push({ step: sample.step, payload });
        void this.drain();
    }

    close(): void {
        this.closed = true;
        this.pending = [];
        this.controller?.abort();
        this.controller = null;
    }

    private async drain(): Promise<void> {
        if (this.sending) return;
        this.sending = true;
        try {
            while (!this.closed && this.pending.length > 0) {
                await this.send(this.pending.shift()!);
            }
        } finally {
            this.sending = false;
        }
    }

    private async send(sample: Pending): Promise<void> {
        const controller = new AbortController();
        this.controller = controller;
        const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
        try {
            const response = await this.fetchFn('/api/telemetry/gameplay', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    user_id: this.userId,
                    payload: sample.payload,
                    signature: this.sign(sample.payload),
                }),
                signal: controller.signal,
            });
            if (!response.ok || this.closed) return;
            const result = await response.json() as Partial<GameplayShadowResult> & { mode?: string };
            const score = result.gameplay_handoff_score;
            if (!this.closed && result.mode === 'shadow' && result.step === sample.step && typeof score === 'number' &&
                Number.isFinite(score) && score >= 0 && score <= 1 && typeof result.shadow_alert === 'boolean') {
                this.onResult({ step: sample.step, gameplay_handoff_score: score, shadow_alert: result.shadow_alert });
            }
        } catch {
            // The optional branch must never stop the cursor session or gameplay.
            // Do not retry: the server may already have processed this action.
        } finally {
            clearTimeout(timer);
            if (this.controller === controller) this.controller = null;
        }
    }
}
