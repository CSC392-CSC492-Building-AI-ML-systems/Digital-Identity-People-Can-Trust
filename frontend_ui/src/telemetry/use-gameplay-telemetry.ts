/** Opt-in, in-memory gameplay telemetry, independent of the cursor transport. */

import { useEffect, useRef, type MouseEvent as ReactMouseEvent } from 'react';
import { BetClickTracker, GameplayTelemetryCollector, type GameplayFeatureSample } from './gameplay-telemetry';

function betTarget(target: EventTarget | null): string | null {
    if (!(target instanceof Element)) return null;
    const button = target.closest<HTMLElement>('[data-gameplay-bet]');
    if (!button || button.hasAttribute('disabled') || button.getAttribute('aria-disabled') === 'true') return null;
    return button.dataset.gameplayBet ?? null;
}

export function useGameplayTelemetry(active: boolean) {
    const collector = useRef<GameplayTelemetryCollector | null>(null);
    const clicks = useRef<BetClickTracker | null>(null);
    if (collector.current === null) collector.current = new GameplayTelemetryCollector();
    if (clicks.current === null) clicks.current = new BetClickTracker();
    const measurements = collector.current;
    const gestures = clicks.current;

    useEffect(() => {
        measurements.reset();
        gestures.reset();
        if (!active) return;

        // Listen in capture phase so releases outside a bet button are observed,
        // including the portalled result dialog. Other pointer events are not stored.
        function onDown(event: PointerEvent) {
            if (event.isPrimary && event.button === 0 && event.pointerType === 'mouse') {
                gestures.pointerDown(event.pointerId, betTarget(event.target), event.timeStamp);
            } else if (event.isPrimary) {
                // Another input modality must not reuse a previous mouse click.
                gestures.pointerDown(event.pointerId, null, event.timeStamp);
            }
        }
        function onUp(event: PointerEvent) {
            if (event.isPrimary && event.pointerType === 'mouse') {
                // Hit-test the release location rather than trusting a captured target.
                const target = document.elementFromPoint(event.clientX, event.clientY);
                gestures.pointerUp(event.pointerId, betTarget(target), event.timeStamp);
            }
        }
        function onCancel(event: PointerEvent) { gestures.pointerCancel(event.pointerId); }
        function onBlur() { gestures.reset(); }
        function clear() { gestures.reset(); measurements.reset(); }

        window.addEventListener('pointerdown', onDown, true);
        window.addEventListener('pointerup', onUp, true);
        window.addEventListener('pointercancel', onCancel, true);
        window.addEventListener('blur', onBlur);
        window.addEventListener('pagehide', clear);
        return () => {
            window.removeEventListener('pointerdown', onDown, true);
            window.removeEventListener('pointerup', onUp, true);
            window.removeEventListener('pointercancel', onCancel, true);
            window.removeEventListener('blur', onBlur);
            window.removeEventListener('pagehide', clear);
            clear();
        };
    }, [active, measurements, gestures]);

    /** Use from a successful bet handler; returns an optional unnormalized vector
     * for later inference. This hook deliberately performs no network requests.
     */
    function recordBet(event: ReactMouseEvent<HTMLElement>, bet: number, balanceBefore: number): GameplayFeatureSample | null {
        if (!active) return null;
        const target = betTarget(event.currentTarget);
        const click = target === null ? null : gestures.consume(target, event.timeStamp, event.detail > 0);
        return measurements.recordBet(performance.now(), bet, balanceBefore, click);
    }

    return { recordBet, getLatestSample: () => measurements.getLatestSample() };
}
