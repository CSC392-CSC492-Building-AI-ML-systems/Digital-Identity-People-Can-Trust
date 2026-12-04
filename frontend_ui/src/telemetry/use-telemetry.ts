/**
 * React hook that monitors the session for as long as the calling page is mounted.
 *
 * It starts a session from the phone verification stored in sessionStorage,
 * sends clicks on the game controls, and bets via recordBet, to the
 * owner-profile model (owner-telemetry.ts), and ends the session on unmount
 * or pagehide.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { endTelemetrySession, startTelemetrySession, type TelemetrySession } from './client';
import { ClickTimer, controlOf, OwnerClient } from './owner-telemetry';

export type TelemetryStatus = 'starting' | 'active' | 'stopped' | 'unverified';
export type TelemetryState = { status: TelemetryStatus; reason: string };

// Written by age-verification.tsx when it creates the phone verification session
export const VERIFICATION_STORAGE_KEY = 'safebet-verification-session';

const START_FAILED_REASON = 'Could not start monitoring. Is python app.py running?';
const PAGE_HIDDEN_REASON = 'Session ended because the page was closed. Reload to keep playing.';

export function useTelemetry() {
    const [state, setState] = useState<TelemetryState>({ status: 'starting', reason: '' });
    const ownerClient = useRef<OwnerClient | null>(null);

    useEffect(() => {
        let cancelled = false;
        let session: TelemetrySession | null = null;
        let ended = false;
        const clicks = new ClickTimer();

        const elementOf = (event: PointerEvent) => (event.target instanceof Element ? event.target : null);
        const onPointerDown = (event: PointerEvent) => {
            const control = controlOf(elementOf(event));
            if (control) clicks.press(control, event.timeStamp);
        };
        const onPointerUp = (event: PointerEvent) => {
            const action = clicks.release(controlOf(elementOf(event)), event.timeStamp);
            if (action) ownerClient.current?.send(action);
        };

        const stopListening = () => {
            document.removeEventListener('pointerdown', onPointerDown, true);
            document.removeEventListener('pointerup', onPointerUp, true);
            ownerClient.current?.stop();
            ownerClient.current = null;
        };

        const cleanup = () => {
            if (cancelled) return;
            cancelled = true;
            stopListening();
            window.removeEventListener('pagehide', onPageHide);
            if (session && !ended) {
                ended = true;
                endTelemetrySession(session.userId);
            }
        };

        // The session is gone once the page is hidden. Lock the game so a page
        // restored from the back/forward cache can't be played unmonitored.
        function onPageHide() {
            cleanup();
            setState({ status: 'stopped', reason: PAGE_HIDDEN_REASON });
        }

        const verificationId = sessionStorage.getItem(VERIFICATION_STORAGE_KEY);
        if (!verificationId) {
            setState({ status: 'unverified', reason: '' });
            return;
        }

        window.addEventListener('pagehide', onPageHide);

        startTelemetrySession(verificationId).then(
            (started) => {
                if (cancelled) {
                    // Unmounted (e.g. StrictMode's dev double-mount) while starting: don't orphan it.
                    if (started) endTelemetrySession(started.userId);
                    return;
                }
                if (!started) {
                    setState({ status: 'unverified', reason: '' });
                    return;
                }

                session = started;
                // The owner-profile model stopping the session locks the game.
                ownerClient.current = new OwnerClient(started, (reason) => {
                    // Actions still queued after cleanup get 401 once the session ends; ignore those.
                    if (cancelled) return;
                    stopListening();
                    setState({ status: 'stopped', reason });
                });

                document.addEventListener('pointerdown', onPointerDown, true);
                document.addEventListener('pointerup', onPointerUp, true);

                setState({ status: 'active', reason: '' });
            },
            () => {
                if (!cancelled) setState({ status: 'stopped', reason: START_FAILED_REASON });
            },
        );

        return cleanup;
    }, []);

    // Call when a round starts, with the balance before the bet.
    const recordBet = useCallback((bet: number, balance: number) => {
        ownerClient.current?.send({ bet, balance });
    }, []);

    return { ...state, recordBet };
}
