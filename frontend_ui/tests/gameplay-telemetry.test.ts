import assert from 'node:assert/strict';
import { test } from 'node:test';
import { BetClickTracker, GameplayTelemetryCollector, GAMEPLAY_PAIR_FEATURE_NAMES } from '../src/telemetry/gameplay-telemetry.ts';

const regularClick = { durationMs: 80, misclick: false };

function near(actual: readonly number[], expected: readonly number[]) {
    assert.equal(actual.length, expected.length);
    actual.forEach((value, index) => assert.ok(Math.abs(value - expected[index]) < 1e-10, `feature ${index}`));
}

test('first bet establishes a timestamp; first complete vector matches Python schema', () => {
    const collector = new GameplayTelemetryCollector();
    assert.equal(collector.recordBet(0, 10, 100, regularClick), null);
    let now = 0;
    for (let i = 0; i < 16; i++) {
        now += 2000;
        assert.equal(collector.recordBet(now, 10, 100, regularClick), null);
    }
    for (let i = 0; i < 7; i++) {
        now += 4000;
        assert.equal(collector.recordBet(now, 20, 100, { durationMs: 100, misclick: true }), null);
    }
    const sample = collector.recordBet(now + 4000, 20, 100, { durationMs: 100, misclick: true });
    assert.ok(sample);
    assert.equal(sample.step, 24);
    assert.equal(sample.features.length, 15);
    assert.equal(sample.features.length, GAMEPLAY_PAIR_FEATURE_NAMES.length);
    near(sample.features, [
        Math.log(2), .1, 80, 0, Math.log(11),
        Math.log(4), .2, 100, 1, Math.log(21),
        Math.log(2), .1, 20, 1, Math.log(21) - Math.log(11),
    ]);
    assert.equal(collector.getLatestSample(), sample);
});

test('rolling recent window evicts the oldest action while the baseline stays fixed', () => {
    const collector = new GameplayTelemetryCollector();
    for (let i = 0; i <= 24; i++) collector.recordBet(i * 2000, 10, 100, regularClick);
    const first = collector.getLatestSample();
    assert.ok(first);
    const second = collector.recordBet(50_000, 30, 100, { durationMs: 160, misclick: true });
    assert.ok(second);
    assert.equal(second.step, 25);
    near(second.features.slice(0, 5), first.features.slice(0, 5));
    assert.ok(Math.abs(second.features[6] - (.1 * 7 + .3) / 8) < 1e-10);
    assert.equal(second.features[7], 90);
    assert.equal(second.features[8], 1 / 8);
});

test('unmeasured or invalid actions clear stale windows and require a new warm-up', () => {
    const collector = new GameplayTelemetryCollector();
    for (let i = 0; i <= 24; i++) collector.recordBet(i * 2000, 10, 100, regularClick);
    assert.ok(collector.getLatestSample());
    assert.equal(collector.recordBet(50_000, 10, 100, null), null);
    assert.equal(collector.getLatestSample(), null);
    for (let i = 26; i < 49; i++) assert.equal(collector.recordBet(i * 2000, 10, 100, regularClick), null);
    assert.equal(collector.recordBet(98_000, 10, 100, regularClick)?.step, 49);
    assert.equal(collector.recordBet(98_000, 10, 100, regularClick), null);
    assert.equal(collector.getLatestSample(), null);
    collector.reset();
    assert.equal(collector.recordBet(0, 10, 100, regularClick), null);
});

test('normal pointer press and release measures duration only once', () => {
    const tracker = new BetClickTracker();
    tracker.pointerDown(1, 'main', 100);
    tracker.pointerUp(1, 'main', 180);
    assert.deepEqual(tracker.consume('main', 181, true), { durationMs: 80, misclick: false });
    assert.equal(tracker.consume('main', 182, true), null);
});

test('missed button release is an observable proxy carried to the next accepted click', () => {
    const tracker = new BetClickTracker();
    tracker.pointerDown(1, 'main', 100);
    tracker.pointerUp(1, null, 180);
    tracker.pointerDown(1, 'dialog', 200);
    tracker.pointerUp(1, 'dialog', 295);
    assert.deepEqual(tracker.consume('dialog', 296, true), { durationMs: 95, misclick: true });
    tracker.pointerDown(1, 'dialog', 300);
    tracker.pointerUp(1, 'dialog', 350);
    assert.deepEqual(tracker.consume('dialog', 351, true), { durationMs: 50, misclick: false });
});

test('keyboard, cancelled, stale, unrelated and mismatched pointer events are not measurements', () => {
    const tracker = new BetClickTracker();
    tracker.pointerDown(1, 'main', 100);
    tracker.pointerUp(1, 'main', 150);
    assert.equal(tracker.consume('main', 151, false), null);
    tracker.pointerDown(1, 'main', 200);
    tracker.pointerCancel(1);
    tracker.pointerUp(1, 'main', 250);
    assert.equal(tracker.consume('main', 251, true), null);
    tracker.pointerDown(1, null, 300);
    tracker.pointerUp(1, 'main', 350);
    assert.equal(tracker.consume('main', 351, true), null);
    tracker.pointerDown(1, 'main', 400);
    tracker.pointerUp(2, 'main', 450);
    assert.equal(tracker.consume('main', 451, true), null);
    tracker.pointerDown(1, 'main', 500);
    tracker.pointerUp(1, 'main', 550);
    assert.equal(tracker.consume('main', 2000, true), null);
});
