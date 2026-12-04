import assert from 'node:assert/strict';
import { test } from 'node:test';
import { LocalOwnerMonitor } from '../src/telemetry/local-owner-monitor.ts';
import { toMeasurements, type OwnerProfile } from '../src/telemetry/owner-scorer.ts';

function storage(): Storage {
    const items = new Map<string, string>();
    return {
        get length() { return items.size; },
        clear: () => items.clear(),
        getItem: key => items.get(key) ?? null,
        key: index => [...items.keys()][index] ?? null,
        removeItem: key => { items.delete(key); },
        setItem: (key, value) => { items.set(key, value); },
    };
}

const population: OwnerProfile[] = [{
    hold: [Math.log(550), 0.1, 40],
    approach_tile: [Math.log(2300), 0.1, 40],
    wager: [Math.log(0.5), 0.1, 40],
}];
const normalClick = { target: 'tile_2', hold_ms: 95, approach_ms: 600 };
const differentClick = { target: 'tile_2', hold_ms: 550, approach_ms: 2300 };

test('click and bet measurements match the Python model inputs', () => {
    assert.deepEqual(toMeasurements(normalClick), [['approach_tile', Math.log(600)], ['hold', Math.log(95)]]);
    assert.deepEqual(toMeasurements({ bet: 10, balance: 1000 }), [['wager', Math.log(0.01)]]);
    assert.deepEqual(toMeasurements({ ...normalClick, hold_ms: null, target: 'board_gap' }), []);
});

test('a saved owner is scored on their next visit and profiles are scoped to the signed-in account', () => {
    const device = storage();
    const create = (profileKey: string, visitId: string) => new LocalOwnerMonitor({
        storage: device, profileKey, visitId, population, alertThreshold: 2, enrollmentBets: 2,
    });

    const short = create('alice', 'short');
    short.record(normalClick);
    short.finish();
    const stopped = create('alice', 'stopped');
    for (let i = 0; i < 2; i += 1) {
        stopped.record(normalClick);
        stopped.record({ bet: 10, balance: 1000 });
    }
    assert.equal(stopped.record(differentClick), false);
    stopped.finish();
    assert.equal(device.length, 0);

    for (let index = 0; index < 3; index += 1) {
        const visit = create('alice', String(index));
        assert.equal(visit.hasSavedProfile, false);
        for (let i = 0; i < 3; i += 1) {
            assert.equal(visit.record(normalClick), true);
            assert.equal(visit.record({ bet: 10, balance: 1000 }), true);
        }
        visit.finish();
        visit.finish();
    }

    const returning = create('alice', 'next');
    assert.equal(returning.hasSavedProfile, true);
    assert.equal(device.length, 1);
    assert.match(device.key(0) ?? '', /:profile$/);
    assert.equal(create('bob', 'next').hasSavedProfile, false);
    assert.equal(returning.record(normalClick), true);
    assert.equal(returning.record(differentClick), false);
    assert.equal(returning.record(normalClick), false);
    returning.finish();
    assert.equal(device.length, 1);
});
