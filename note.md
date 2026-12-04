# Safebet API integration guide

*For the front-end team. This covers only the API calls: what to send, when, and what to do with each response. How you build the screens, store state, or capture events is up to you.*

All endpoints are under `/api` on the backend (in development, Vite proxies `/api` to it). Every request and response body is JSON unless stated otherwise.

## Signed-in browser sessions

The Mines frontend sends the account bearer token when it creates an age verification and starts a game session. The session start response includes an account-specific `profile_key` and the comparison population. The browser uses them to load and score the owner profile on the device. It sends no click or bet measurements to Flask.

The browser ends a game with `POST /api/session/end`. Send `user_id`, a boolean `reverify`, and the HMAC-SHA256 hex signature over `owner:session-end:<user_id>:<0-or-1>` using the session's `hmac_secret`. Set `reverify` to `true` when the local detector stops play. Flask then retires the age verification for that session.

The remaining examples describe the legacy server-side telemetry flow.

---

## What changed from the previous version

| Before | Now |
|---|---|
| `POST /api/telemetry/submit` with cursor points every 150 ms | **Removed.** Calls to it get `404`. Remove the cursor sampler |
| — | **New:** `POST /api/telemetry/action`, one message per click and one per bet |
| Signature over `x:…\|y:…\|ts:…` in the body | Signature over the **raw request body**, sent in the `X-Telemetry-Signature` header |
| `/api/session/start` returned `fl_round` | No longer returned |
| `/api/session/end` returned `federated_update` | No longer returned |

The verification calls (`/api/verification/...`) and the session start/end calls are unchanged apart from the two removed fields.

---

## The flow at a glance

```
Desktop                          Phone                         Backend
───────                          ─────                         ───────
1. POST /verification/sessions ──────────────────────────────▶ session_id
2. show QR code (link to phone page with session_id)
                                 3. POST .../{id}/document ──▶ verified + credential
4. GET .../{id} (poll) ──────────────────────────────────────▶ status: verified
5. POST /session/start ──────────────────────────────────────▶ user_id, hmac_secret
6. POST /telemetry/action (each click, each bet) ────────────▶ pass / stop
7. POST /session/end (when the page closes) ─────────────────▶ wiped
```

---

## 1. Create a verification session (desktop)

`POST /api/verification/sessions` with no body.

| Response | Meaning | What to do |
|---|---|---|
| `201 {"session_id": "…", "expires_in": 600}` | Created; valid for `expires_in` seconds | Show a QR code linking to your phone upload page with this `session_id`. Keep the ID for polling and for step 5 |

## 2. Upload the licence photo (phone)

`POST /api/verification/sessions/{session_id}/document` as `multipart/form-data` with one field, `document`: a JPEG, PNG or WebP photo of the **back** of the licence, at most 10 MB.

| Response | Meaning | What to do |
|---|---|---|
| `200 {"status": "verified", "proof": {…}}` | Age confirmed | Tell the user to return to the desktop |
| `400 {"status": "scan_failed", "error": "…"}` | No file, wrong file type, or not a readable image | Show `error`; let them retake |
| `403 {"status": "underage"}` | Under the legal age | Show that they cannot continue. No credential exists |
| `404 {"error": "…"}` | Session expired or unknown | Ask them to scan a new QR code |
| `409 {"error": "…"}` | Already processing or finished | Ignore (duplicate upload) |
| `413 {"status": "scan_failed", "error": "…"}` | File over 10 MB | Show `error`; let them retake |
| `422 {"status": "scan_failed" \| "wrong_barcode" \| "unsupported", "error": "…"}` | Barcode not found, wrong barcode, or not a supported licence | Show `error`; let them retake |
| `500` / `503 {"status": "scan_failed", "error": "…"}` | Server problem | Show `error`; let them retry |

The `error` texts are written for players and can be shown as they are.

## 3. Wait for the result (desktop)

`GET /api/verification/sessions/{session_id}`, polled every 1–2 seconds.

| Response | What to do |
|---|---|
| `200 {"status": "waiting_for_photo" \| "processing", …}` | Keep polling |
| `200 {"status": "verified", "proof": {…}}` | Stop polling; go to step 4 |
| `200 {"status": "underage" \| "scan_failed" \| "wrong_barcode" \| "unsupported", "error": …}` | Show the result. Failed scans can be retried from the phone with the same QR code |
| `404` | Expired, or retired after a stop. Discard the stored session ID and create a new one (step 1) |

## 4. Start a play session (desktop)

`POST /api/session/start` with `{"verification_session_id": "…"}`.

| Response | What to do |
|---|---|
| `200 {"message": "…", "user_id": "…", "hmac_secret": "…", "zkp_proof": {…}}` | Keep `user_id` and `hmac_secret` in memory for this page only. `zkp_proof` is the signed "19+" credential |
| `403 {"error": "Age verification required."}` | The verification is missing, expired, used up, or was stopped. Discard the stored verification ID and send the player to verify again (step 1) |

Notes:

- Calling start again with the same verification (page reload, React StrictMode) replaces the previous play session. The old `user_id` stops working (`401`).
- One verification allows 6 starts within its 10 minutes. After that, start returns `403`.
- Do not store `hmac_secret` in `localStorage` or send it anywhere else.

## 5. Send clicks and bets (desktop, during play)

`POST /api/telemetry/action`, one request per action. These are the only data the backend uses to check that the same person is still playing.

### Click message

Send one when the player releases the mouse button or finger.

```json
{"user_id": "…", "timestamp": 183402.5, "target": "tile_7", "hold_ms": 92, "approach_ms": 640}
```

| Field | Value |
|---|---|
| `user_id` | From step 4 |
| `timestamp` | Milliseconds. Must be **higher than in the previous message** of this session |
| `target` | What was clicked: `"tile_<n>"` for a tile (any number), or exactly `"bet-amount"`, `"place-bet"`, `"cash-out"`, `"play-again"`. Other names are allowed (max 64 characters) but only these are used for timing |
| `hold_ms` | Release time − press time, **only if the press and the release were on the same target**; otherwise `null` |
| `approach_ms` | This press time − the previous release time (on any target); `null` for the first click of the session |

Measure all times with one clock (for example `performance.now()`), and use the same clock for `timestamp`.

### Bet message

Send exactly one per round, when the bet is placed, before that round's clicks.

```json
{"user_id": "…", "timestamp": 183950.0, "bet": 15.4, "balance": 1000}
```

| Field | Value |
|---|---|
| `bet` | Amount wagered |
| `balance` | Balance **before** the bet is deducted |

The backend uses bet messages to count rounds, so one per round matters.

### Signing

1. Build the body string once: `const body = JSON.stringify(message)`.
2. Compute HMAC-SHA256 of that exact string (UTF-8), keyed with `hmac_secret` (UTF-8), as lowercase hex.
3. Send it in the header `X-Telemetry-Signature`, with `Content-Type: application/json`, and send **that same string** as the body. Re-serializing the object after signing breaks the signature.

### Sending rules

- **Send in order, one at a time.** The backend rejects a timestamp that is not higher than the last one it accepted, so two requests that overtake each other make the later-sent one fail as a replay. Queue messages and wait for each response before sending the next.
- **Do not retry a failed request.** If the network drops a message, skip it; losing one action is harmless, but a retry the server already received is rejected as a replay. Stop only after several network failures in a row.

### Responses

| Response | Meaning | What to do |
|---|---|---|
| `200 {"message": "pass", "phase": "learning"}` | Accepted. The backend is still learning how this player plays (roughly the first six rounds) | Continue |
| `200 {"message": "pass", "phase": "monitoring", "score": 0.42}` | Accepted; play matches this session's player | Continue. `score` is for debugging only |
| `403 {"message": "stop", "reason": "…", "score": …}` | Play no longer looks like the same person | **Lock the game** and show `reason` (it tells the player to reload and verify again). The verification is deleted on the server, so also discard the stored verification ID |
| `403 {"message": "stop", "reason": "Session stopped. …"}` | Session was already stopped | Keep the game locked |
| `403 {"message": "stop", "reason": "Signature mismatch"}` | Signing bug | Lock; check the signing steps above |
| `403 {"message": "stop", "reason": "Replay attack or negative time delta."}` | Timestamp not increasing, or a request was sent twice | Lock; check the sending rules above |
| `400 {"message": "stop", "reason": "Malformed telemetry message."}` | Body or field types wrong | Lock; fix the message format |
| `401 {"message": "stop", "reason": "Invalid session"}` | `user_id` unknown, ended, or replaced by a newer start | Start a new session (step 4) |

## 6. End the session (desktop, when the page closes)

`POST /api/session/end` with `{"user_id": "…"}`. `navigator.sendBeacon` is supported: a JSON body sent as `text/plain` is accepted.

Optional but recommended: add `timestamp` and `signature`, where `signature` is the lowercase hex HMAC-SHA256 of the string `end:{user_id}|ts:{timestamp}`, keyed with `hmac_secret`, and `timestamp` is at least the last action's timestamp. The backend will later require this.

| Response | Meaning |
|---|---|
| `200 {"message": "Session successfully wiped and terminated."}` | Everything about the session is deleted. The verification stays valid for the rest of its 10 minutes, so a reload can call start again |
| `404 {"error": "Session not found."}` | Already ended, replaced, or bad signature. Nothing to do |

---

## Checklist

- [ ] Cursor sampler and `/api/telemetry/submit` calls removed.
- [ ] Every click sends a click message on release, with `target`, `hold_ms` and `approach_ms` measured as above.
- [ ] Every round sends exactly one bet message with the balance before the bet.
- [ ] Bodies signed as the exact string sent; signature in `X-Telemetry-Signature`.
- [ ] Messages sent one at a time, timestamps increasing, failed requests not retried.
- [ ] On a `403` stop: game locked, `reason` shown, stored verification ID discarded.
- [ ] On a `403` from start or a `404` from the status poll: player sent to verify again.
- [ ] `/api/session/end` sent when the page closes.