import assert from 'node:assert/strict';
import { createHmac } from 'node:crypto';
import { test } from 'node:test';
import { GameplayShadowClient, canonicalGameplayPayload, type GameplayShadowResult } from '../src/telemetry/gameplay-client.ts';

const userId = 'unit-test-session';
const secret = 'test-key';
const sign = (payload: string) => createHmac('sha256', secret).update(canonicalGameplayPayload(userId, payload)).digest('hex');
const sample = (step: number) => ({ step, features: Array.from({ length: 15 }, (_, index) => index / 10) });
const nextTick = () => new Promise<void>(resolve => setImmediate(resolve));

test('gameplay transport signs exact derived payloads and preserves request order', async () => {
    const requests: { user_id: string; payload: string; signature: string }[] = [];
    const results: GameplayShadowResult[] = [];
    let releaseFirst!: () => void;
    const firstPending = new Promise<void>(resolve => { releaseFirst = resolve; });
    const fetchFn: typeof fetch = async (url, init) => {
        assert.equal(url, '/api/telemetry/gameplay');
        const request = JSON.parse(init?.body as string);
        requests.push(request);
        if (requests.length === 1) await firstPending;
        return Response.json({ mode: 'shadow', step: JSON.parse(request.payload).step, gameplay_handoff_score: .5, shadow_alert: false });
    };
    const client = new GameplayShadowClient(userId, sign, result => results.push(result), fetchFn);
    client.enqueue(sample(24));
    client.enqueue(sample(25));
    client.enqueue(sample(25)); // do not send the same action twice
    assert.equal(requests.length, 1);
    releaseFirst();
    for (let i = 0; i < 10 && results.length < 2; i++) await nextTick();
    assert.deepEqual(requests.map(request => JSON.parse(request.payload).step), [24, 25]);
    for (const request of requests) {
        assert.equal(request.user_id, userId);
        assert.equal(request.signature, sign(request.payload));
        assert.deepEqual(Object.keys(JSON.parse(request.payload)).sort(), ['features', 'step']);
    }
    assert.deepEqual(results.map(result => result.step), [24, 25]);
    client.close();
});

test('failed optional requests are not retried and do not prevent subsequent scores', async () => {
    const steps: number[] = [];
    const results: GameplayShadowResult[] = [];
    const fetchFn: typeof fetch = async (_url, init) => {
        const step = JSON.parse(JSON.parse(init?.body as string).payload).step;
        steps.push(step);
        if (step === 24) throw new Error('temporary network failure');
        if (step === 25) return Response.json({ error: 'unavailable' }, { status: 503 });
        return Response.json({ mode: 'shadow', step, gameplay_handoff_score: .8, shadow_alert: true });
    };
    const client = new GameplayShadowClient(userId, sign, result => results.push(result), fetchFn);
    client.enqueue(sample(24));
    client.enqueue(sample(25));
    client.enqueue(sample(26));
    for (let i = 0; i < 10 && results.length < 1; i++) await nextTick();
    assert.deepEqual(steps, [24, 25, 26]);
    assert.deepEqual(results, [{ step: 26, gameplay_handoff_score: .8, shadow_alert: true }]);
    client.close();
});

test('closing a gameplay transport aborts work and discards queued samples', async () => {
    let signal: AbortSignal | null | undefined;
    let sent = 0;
    const results: GameplayShadowResult[] = [];
    const fetchFn: typeof fetch = async (_url, init) => {
        sent++;
        signal = init?.signal;
        return new Promise<Response>((_, reject) => signal?.addEventListener('abort', () => reject(new Error('closed'))));
    };
    const client = new GameplayShadowClient(userId, sign, result => results.push(result), fetchFn);
    client.enqueue(sample(24));
    client.enqueue(sample(25));
    client.close();
    client.enqueue(sample(26));
    await nextTick();
    assert.equal(signal?.aborted, true);
    assert.equal(sent, 1);
    assert.deepEqual(results, []);
});
