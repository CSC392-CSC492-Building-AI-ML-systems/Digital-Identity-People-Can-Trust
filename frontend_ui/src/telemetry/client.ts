/**
 * Session API: start a monitored session after age verification, and end it.
 *
 * Clicks and bets for the owner-profile model are sent by owner-telemetry.ts.
 * (The cursor TelemetryClient is archived in old code/cnn.)
 */

export type TelemetrySession = { userId: string; hmacSecret: string };

const JSON_HEADERS = { 'Content-Type': 'application/json' };

/**
 * Open a session for a completed phone verification.
 *
 * Returns null when the backend refuses it (403: missing, expired or
 * unverified). Throws on any other failure, including network errors.
 */
export async function startTelemetrySession(
    verificationSessionId: string,
    fetchFn: typeof fetch = fetch,
): Promise<TelemetrySession | null> {
    const response = await fetchFn('/api/session/start', {
        method: 'POST',
        headers: JSON_HEADERS,
        body: JSON.stringify({ verification_session_id: verificationSessionId }),
    });

    if (response.status === 403) return null;
    if (response.status !== 200) throw new Error(`Session start failed (HTTP ${response.status}).`);
    const body = await response.json();

    return { userId: body.user_id, hmacSecret: body.hmac_secret };
}

// End a session with a beacon, which still goes out while the page unloads
export function endTelemetrySession(
    userId: string,
    beacon: (url: string, data: Blob) => boolean = navigator.sendBeacon.bind(navigator),
): void {
    const data = new Blob([JSON.stringify({ user_id: userId })], { type: 'application/json' });
    beacon('/api/session/end', data);
}
