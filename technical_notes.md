# Technical notes

*Written by the team for the course TA / marker.*

This document covers how we built the system, how to run and test it, and how data moves through it from launch to shutdown. It also maps the work to our proposal deliverables and is candid about where we changed course. For setup, configuration and step-by-step testing, see the [README](README.md).

---

## 1. System overview

We built two layers:

1. **A minimal-disclosure age credential.** A one-time document check turns the PDF417 barcode on the back of a Canadian driver's licence into a signed "19+" credential. We read only the date of birth, only in memory, and never write the photo or the date to disk. Players sign in first (username and password), and each verification belongs to their account.
2. **Continuous assurance with an owner profile.** The browser measures each click on the game's controls (how long it is held, and the time since the previous click) and each bet (as a share of the balance). For a signed-in player it learns an **owner profile** from their first three qualifying visits and keeps only that summary on the device. On later visits it scores every click and bet against the owner and 60 other players' profiles supplied by the server. When the score passes the alert threshold, the browser pauses play and ends the session with a signed "verify again" flag, and the server retires the verification. At the end of a normal visit, the browser sends its saved profile summary; the server clips and noises it and forwards it to the **population federated-learning server**, which blends batches of summaries into the shared "other players" profiles.

```mermaid
flowchart TD
    FE["frontend_ui (demo casino)<br/>age-verification.tsx · mines-game.tsx<br/>telemetry/: owner-telemetry · local-owner-monitor · owner-scorer"]
    APP["app.py<br/>Flask API"]
    AUTH["auth_db.py<br/>data/safebet.db"]
    subgraph ZKP["zkp/"]
        UIU["user_identaty_util.py<br/>extract_identity_from_image()"]
        ZU["zkp_util.py<br/>load_or_create_issuer_key() · create_zkp() · check_zkp()"]
        ZC["config.py<br/>OPERATOR_PROVINCE → LEGAL_AGE · USE_W3C_VC"]
        KEY[("keys/issuer_private.pem<br/>keys/issuer_public.pem")]
    end
    subgraph MVF["modelVF/"]
        CFG["configs.py"]
        OP["inference/owner_profile.py<br/>load_population() · server-side scorer (legacy)"]
        POP[("owner_population.json<br/>60 training players")]
        PFL["federated_learning/population_fl.py<br/>privatize_profile() · PopulationAggregator"]
    end
    FLS["federated_learning/population_fl_server.py<br/>separate process, port 5433"]
    FLPOP[("owner_population_fl.json")]

    FE -- "HTTP /api/*" --> APP
    APP --> AUTH
    APP --> UIU
    APP --> ZU
    APP --> CFG
    APP --> OP
    APP --> PFL
    OP --> POP
    UIU --> ZC
    ZU --> ZC
    ZU --> KEY
    APP -. "HTTP: get population, submit summaries" .-> FLS
    FLS --> PFL
    FLS --> FLPOP
```

Solid arrows are imports and calls in our code; the dotted arrow is an HTTP call. If the federated-learning server is not running, `app.py` falls back to `owner_population.json` and play is never blocked.

### Import mechanics

`app.py` adds only the project root to `sys.path` and imports packages by their full names:

| Import in `app.py` | Resolves to |
|---|---|
| `from zkp import user_identaty_util, zkp_util` | `zkp/` (namespace package; no `__init__.py`) |
| `from modelVF import configs as cfg` | `modelVF/configs.py` |
| `from modelVF.inference import owner_profile` | `modelVF/inference/owner_profile.py` |
| `from modelVF.federated_learning.population_fl import ...` | `modelVF/federated_learning/population_fl.py` |
| `import auth_db` | `auth_db.py` |

Both `zkp` modules use `from . import config`, which resolves to `zkp/config.py`. That is a different file from `modelVF/configs.py`.

---

## 2. Repository map

| Path | What it is |
|---|---|
| `app.py` | Flask API: accounts, verification sessions, monitored sessions, re-verification, forwarding profile summaries to federated learning |
| `auth_db.py` | SQLite accounts: usernames and password hashes (Werkzeug), in `data/safebet.db` |
| `zkp/zkp_util.py` | Issuer key, nonce, age check, ECDSA P-256 signing, W3C VC wrapping, verification |
| `zkp/user_identaty_util.py` | Image → PDF417 → AAMVA date of birth (web path); legacy desktop scanner |
| `zkp/config.py` | Province age table, `OPERATOR_PROVINCE`, `LEGAL_AGE`, credential TTL, key path |
| `zkp/keys/` | Issuer keypair, created on first run (**git-ignored**) |
| `zkp/tests/` | `zkp_util_test.py`, `user_identaty_util_test.py` |
| `modelVF/configs.py` | Model, server and federated-learning settings |
| `modelVF/inference/owner_profile.py` | The owner-profile model in Python: measurements, profiles and scoring. The browser version matches it exactly |
| `modelVF/owner_population.json` | Profiles of the 60 training players (no identities) |
| `modelVF/federated_learning/` | `population_fl.py` (privatize and blend summaries) and `population_fl_server.py` (the FL service) |
| `modelVF/pre_training/` | `build_owner_population.py`, `evaluate_owner_profile.py`, `evaluate_in_session.py`, `mines_resplit.py` (the data split) |
| `modelVF/demo/` | `run_demo.py` (the TA demo) and exported synthetic owner profiles |
| `modelVF/tests/` | Model, route, federated-learning and demo tests |
| `dataset_tools/output/dataset-longitudinal/` | The synthetic Mines dataset: 100 players × 15 visits |
| `frontend_ui/` | React + Vite demo casino ("Mines"), sign-in and verification screens, and the browser monitor in `src/telemetry/` |
| `frontend_ui/tests/` | Browser-side tests (`npm run test:telemetry`) |
| `full_startup.py` | Cross-platform launcher that builds `.venv` and the UI, starts all services, and stops them |
| `data/`, `logs/` | Created at run time (**git-ignored**) |

Earlier prototypes (the TACD and Mines cursor CNNs, the gameplay MLP and the first logistic-regression model) were removed from the repository and remain in the git history.

---

## 3. Running it

The only prerequisite is Python 3.10+ (we tested 3.11–3.13; 3.13 is recommended). A Python script cannot install Python itself, so that is the one thing the TA installs by hand (https://www.python.org/downloads/; on Windows, tick "Add python.exe to PATH").

| macOS / Linux | Windows |
|---|---|
| `python3 full_startup.py` | `py full_startup.py` (or double-click the file) |

`full_startup.py` uses only the standard library and does the following:

- Checks the Python version.
- Checks for Node.js 20+. If it is missing or too old, it offers to install it with Homebrew on macOS or winget on Windows, and points to nvm on Linux.
- Creates or repairs `.venv`, upgrades pip and installs `requirements.txt`. A venv copied from another OS fails the health check and is rebuilt. Any core package `requirements.txt` misses (`flask`, `cryptography`, `Pillow`, `zxing-cpp`) is installed and import-checked. On Debian/Ubuntu, where Python ships without the venv module, it offers to install `python3.X-venv` with apt.
- Runs `npm ci` in `frontend_ui/`.
- Runs the `zkp` unit tests. Failures are logged and the launch continues.
- Checks that the population file `modelVF/owner_population.json` exists, and stops with an explanation if it does not.
- Starts the population FL server, the Flask API (with the debugger and reloader **off**) and Vite, each in its own process group with its own log.
- Smoke-tests the API, prints the URLs, then watches the services.
- On Ctrl+C, a closed terminal, or any service crashing, it stops the whole process tree. On Windows it uses `taskkill /T`; on macOS/Linux it signals the process group. If it fails in a double-clicked Windows window, it waits for Enter so the error can be read.

Options: `--local` (only this computer can connect), `--skip-tests`, `--recreate-venv`. Manual setup is in the README.

## 4. Program lifecycle: from launch to shutdown

This is everything the program does from the moment the launcher runs until it stops, and what it writes where.

```mermaid
flowchart TD
    S["full_startup.py<br/>check Python + Node, create .venv, pip install"] --> N["npm ci<br/>frontend_ui/node_modules"]
    N --> T["Unit tests<br/>logs/tests.log"]
    T --> M{"owner_population.json<br/>exists?"}
    M -- no --> STOP["Stop with an explanation"]
    M -- yes --> F["Start population FL server"]
    F --> A["Start Flask API<br/>import app.py: population, issuer key, accounts DB"]
    A --> V["Start Vite (demo UI)"]
    V --> R["Running: serve users (§5)"]
    R --> X["Ctrl+C / terminal closed / crash"]
    X --> K["Stop every process tree<br/>all in-memory state is gone"]
```

| # | Stage | What happens | Written to disk | Held in memory | Removed when |
|---|---|---|---|---|---|
| P1 | Python environment | `full_startup.py` checks for Node, builds `.venv` and installs packages | `.venv/`, pip cache (and Node, only if you accept the install) | — | When you delete `.venv/` |
| P2 | `npm ci` | Installs UI packages | `frontend_ui/node_modules/` | — | Each run replaces it |
| P3 | Unit tests | Runs `zkp` tests | `logs/tests.log` | — | Overwritten next run |
| P4 | Population check | Confirms `modelVF/owner_population.json` exists | — | — | — |
| P5 | Population FL server | Serves the population and buffers submitted summaries | `logs/population_fl.log`; after each round of 5 summaries, `modelVF/owner_population_fl.json` (no identities) | The current population and the pending summaries | Pending summaries at shutdown; the FL population file is kept until deleted |
| P6 | Flask import of `app.py` | Loads the population, `load_or_create_issuer_key()`, `auth_db.init_db()`; empty session and login-token dictionaries | First run only: `zkp/keys/issuer_private.pem` (mode 600) and `issuer_public.pem`; `data/safebet.db` | Population, issuer key, session and token dictionaries | Memory at shutdown; key files and the accounts database are kept |
| P7 | Vite | Serves the demo UI | `logs/frontend.log` | — | At shutdown |
| P8 | Running | Handles users (§5) | `logs/app.log`: one access line per request (client IP, method, path, status). **No request bodies and no personal data**; new accounts are added to `data/safebet.db` | Sessions (§5) | Per §5 |
| P9 | Shutdown | Ctrl+C, terminal closed (SIGHUP), SIGTERM, or a service crash | — | **All** verification and monitored sessions, HMAC secrets and login tokens are discarded | Immediately |

After shutdown the project leaves `.venv/`, `node_modules/`, `logs/`, `zkp/keys/`, `data/safebet.db` (usernames and password hashes) and, if any FL round ran, `modelVF/owner_population_fl.json` (noised profile summaries, no identities). None of these contain identity documents or birth dates. The access log contains client IP addresses, which can count as personal information under PIPEDA, so we recommend deleting `logs/` after grading. Each player's owner profile lives in **their browser's local storage**, not on our server.

---

## 5. User lifecycle

A player signs in, verifies once on their phone, plays on the desktop, and leaves. This is what we hold at each stage:

| Stage | What we hold | Where | Removed |
|---|---|---|---|
| Account | Username and password hash; a login token | `data/safebet.db`; the token in server memory | The account stays until deleted from the database; tokens at logout or shutdown |
| Verify | The licence photo and the date of birth | Server memory only | Photo zeroed as soon as the barcode is read; date of birth dropped after the age decision |
| Verified | A signed "19+" credential with no personal details, tied to the account | Server memory | When the verification expires (10 minutes), or when a handoff is detected |
| Play | The current visit's click and bet measurements; the session's HMAC key | Measurements in the browser only; the key on both sides | When the visit ends. **Nothing about play is sent to the server during the visit** |
| Learning (first 3 qualifying visits) | Each qualifying visit's measurements | The browser's local storage | Deleted as soon as the profile is built |
| Owner profile | About 21 numbers: the centre, spread and count for each measured channel | The browser's local storage | When the player clears their browser data |
| Model updates | At a normal end, the saved profile summary | Sent to the server, which clips it, adds noise and forwards it; the FL server buffers it | The server keeps nothing; the FL server blends each batch of 5 into `owner_population_fl.json` |
| Stopped (handoff) | Nothing new; no profile is sent | — | The session and its verification are deleted, so the player must verify again |

An under-age licence never produces a credential. Session limits and reloads are covered in §8.

---

## 6. API reference

| Method & path | Body | Success | Errors |
|---|---|---|---|
| `POST /api/auth/register` | `{username, password}` | `201 {message, token, username, user_id}` | `400` invalid input, `409` username taken |
| `POST /api/auth/login` | `{username, password}` | `200 {message, token, username, user_id}` | `400`, `401` wrong username or password |
| `GET /api/auth/me` | header `Authorization: Bearer <token>` | `200 {username, user_id}` | `401` |
| `POST /api/auth/logout` | header `Authorization: Bearer <token>` | `200` | — |
| `POST /api/verification/sessions` | none; a `Bearer` token ties it to the account | `201 {session_id, expires_in}` | `401` invalid token |
| `GET /api/verification/sessions/<id>` | none | `200 {status, proof, error}` | `404` expired, unknown or retired |
| `POST /api/verification/sessions/<id>/document` | multipart, field `document` (JPEG/PNG/WebP) | `200 {status:"verified", proof}` | `400`, `403 underage`, `409`, `413`, `422`, `500`, `503` (below) |
| `POST /api/session/start` | `{verification_session_id}`, with the `Bearer` token | `200 {message, user_id, hmac_secret, zkp_proof, fl_round}`; for an account also `{profile_key, population, alert_threshold, enrollment_bets}` | `401` invalid token; `403` missing, expired, retired, not verified, another account's verification, credential invalid, or start limit reached |
| `POST /api/session/end` | Signed-in: `{user_id, reverify, signature}`, plus an optional `profile` on a normal end. Legacy: `{user_id}` (optionally `timestamp`, `signature`). A JSON body sent as `text/plain` (`navigator.sendBeacon`) is accepted | `200 {message, federated_update}` | `404` unknown session or bad signature |
| `POST /api/telemetry/action` | **Legacy sessions without an account only; the current front end does not call it.** `{user_id, timestamp}` plus a click `{target, hold_ms, approach_ms}` or a bet `{bet, balance}` | `200 {message:"pass", phase}` | `400`, `401`; `403` signature mismatch, replay or handoff stop; `409` for signed-in sessions |

**Population FL server** (`population_fl_server.py`, port 5433, localhost only): `GET /api/fl/model` returns `{fl_round, threshold, channels, population, pending_buffer, required_for_round}`; `POST /api/fl/submit` takes `{profile}` and returns the buffering or aggregation status.

**Document errors:**

| Code | Meaning |
|---|---|
| 400 | No file, wrong MIME type, or unreadable / over-25 MP image |
| 413 | Over `MAX_DOCUMENT_BYTES`. Also over `MAX_CONTENT_LENGTH`; our error handler returns the same JSON shape |
| 422 | `not_found`, `wrong_barcode` or `unsupported` |
| 403 | Under `LEGAL_AGE` (also for a malformed date) |
| 409 | Session already processing or finished |
| 503 | Decoder dependencies missing |
| 500 | Any other scanner error (logged) |

**Signatures** (all HMAC-SHA256 with the session's `hmac_secret`, hex digest, compared with `hmac.compare_digest`):

| Message | Signed text |
|---|---|
| Signed-in session end | `owner:session-end:{user_id}:{0 or 1}` (1 = verify again) |
| Legacy telemetry action | The raw request body, sent in the `X-Telemetry-Signature` header |
| Legacy session end (optional) | `end:{user_id}|ts:{timestamp}` |

---

## 7. Document scanning pipeline

`extract_identity_from_image(image_bytes)` reads the PDF417 barcode from an ordinary phone photo, so users never have to crop a private document.

1. Open from memory with Pillow. Reject images over 25 MP to guard against decompression bombs. Apply EXIF orientation.
2. Try PDF417 on the full image with `zxingcpp.read_barcodes(..., formats=PDF417, return_errors=True)`.
3. Downscale to ≤ 3200 px, apply greyscale + `autocontrast(cutoff=1)`, then try the whole image and four overlapping 75% crops.
4. Deskew at ±12°, ±20° and ±28°.
5. Accept only an AAMVA payload (an `ANSI` + ≥ 6-digit header) with a valid `DBB`. We call `_parse_aamva_barcode(text, include_names=False)`, so **only the date of birth is ever extracted**.
6. Classify failures as `unsupported`, `not_found` or `wrong_barcode` so the UI can give useful feedback.

**AAMVA parsing.** AAMVA stores one data element per line. We anchor each element code to the start of its line (or directly after the `DL`/`ID` subfile type) and read its value only up to the end of that line. This fixed two bugs in our earlier regex:

- A name could run on into the following fields, because the old pattern matched newlines.
- An element code inside a name was taken for a field. For example, `DAC` inside `DACOSTA` was read as the start of a first name.

`DBB` must be exactly 8 digits, in the Canadian `CCYYMMDD` format.

**Legacy desktop scanner.** `get_identaty("drivers_licance")` is not used by the API. It now captures only the back of the card and returns only the date of birth. Its `D` mock-scan shortcut works only when `ZKP_DEV_OVERRIDE=1`.

---

## 8. The age credential

### Issuer key

When the API starts, `load_or_create_issuer_key()` loads `zkp/keys/issuer_private.pem`, creating it on first run with mode 600 and `O_EXCL`, so only one worker can create it. It also writes `issuer_public.pem` for relying parties. `ZKP_ISSUER_PRIVATE_KEY_PEM` can supply the key from a secret store instead. Every credential is signed with this single key. (An earlier version generated a throwaway key per credential and embedded it, so anyone could have forged a credential.)

### What is signed

```
message   = f"{user_id}:age_verified_{LEGAL_AGE}_plus:{nonce}:exp={expirationDate}"
signature = ECDSA-P256-SHA256(issuer_private_key, message)
```

The expiry is inside the signed message, so editing or removing `expirationDate` breaks the signature. In raw-hex mode (`USE_W3C_VC = False`) there is no expiry, and the message keeps its original form.

### Output (`USE_W3C_VC = True`)

```json
{
  "@context": ["https://www.w3.org/2018/credentials/v1",
               "https://www.w3.org/2018/credentials/examples/v1"],
  "type": ["VerifiableCredential", "AgeVerificationCredential"],
  "issuer": "urn:did:zkp_system",
  "issuanceDate": "<UTC ISO-8601>",
  "expirationDate": "<UTC ISO-8601, +30 min>",
  "credentialSubject": { "id": "urn:did:user:<random 16 hex>", "age_verified_19_plus": true },
  "proof": { "type": "EcdsaSecp256r1Signature2019",
             "verificationMethod": "<issuer public key PEM>",
             "proofValue": "<hex DER signature>",
             "challenge": "<the signed nonce>" }
}
```

The credential contains no name, birth date, licence number or address, and the subject ID is new for each verification, so two credentials cannot be linked.

Anyone holding the published `issuer_public.pem` can verify a credential offline with `check_zkp(<id after "urn:did:user:">, proof.challenge, credential, issuer_public_pem)`. That checks the signature and the expiry.

### Verification at login (D1.2)

When a credential is issued, we keep `proof_user_id` and `proof_nonce` on the server. `/api/session/start` calls `check_zkp(proof_user_id, proof_nonce, credential, ISSUER_PUBLIC_PEM)` against the **pinned issuer key**, never against the key embedded in the credential. It rejects a credential that is expired, tampered with, or signed by another key.

### One verification, one live session

- A verification started by a signed-in player belongs to that account: only the same account can open a session with it.
- Each verification opens one telemetry session at a time. A repeated start replaces the previous session, up to six starts, and only within the verification's TTL.
- A stop deletes the verification, so the next session needs a fresh licence check. A normal end keeps it until its TTL, because the client ends its session on every reload.
- Telemetry `user_id`s are now 128-bit (32 hex characters) instead of 64-bit, which makes them impractical to guess.

### Terminology

The module is named `zkp`, but the mechanism is a **minimal-disclosure signed attestation**. Our server sees the date of birth for a moment and signs only "19+". The relying party learns nothing more, so the privacy outcome matches our proposal. It is still not a zero-knowledge proof in the cryptographic sense. A true ZK design, such as BBS+ signatures with a range proof or a zk-SNARK, is our main item of future work.

---

## 9. Continuous assurance

### Measurements
`frontend_ui/src/telemetry/owner-telemetry.ts` watches presses on the labelled game controls (`data-mines-action`, `data-mines-tile`, `data-mines-board`), named exactly as the dataset recorder named them. Every value is taken on a log scale:

| Channel | Meaning |
|---|---|
| `hold` | Release time minus press time, when both happen on the same control |
| `approach_<control>` | Press time minus the previous release, for `tile`, `bet-amount`, `place-bet`, `cash-out` and `play-again` |
| `wager` | Bet ÷ balance before the bet |

These match `to_observations()` in `modelVF/inference/owner_profile.py` and the dataset's measurements; `frontend_ui/tests/` checks this.

### Learning the owner
`local-owner-monitor.ts` stores a visit's measurements in local storage only if the visit **qualifies**: at least `OWNER_ENROLMENT_BETS` (5) bets and not stopped. Once three visits qualify, it builds the profile from them (per channel: median, 1.4826 × median absolute deviation, and count), saves it under `safebet-owner-v1:<profile_key>:profile`, and deletes the visit measurements. `profile_key` is the account ID plus its creation time, so profiles are separate for each account on each browser. Each visit keeps at most 2,000 measurements. Until the profile exists, a visit is still checked within itself after its first 5 bets.

### Scoring
`owner-scorer.ts` is a line-for-line port of `OwnerSession` in `owner_profile.py`:

1. Thin profiles are pulled toward the population (weight n / (n + 5)).
2. Each measurement is scored under the owner and under each of the 60 other players with a Student-t density (4 degrees of freedom).
3. Each other player gets a running evidence total: it fades by 0.95 per action, ignores differences under 0.10, and one action can move it at most 3.
4. The session score is the log-mean-exp of those totals. Play is paused when it passes `OWNER_ALERT_THRESHOLD` (5.29), which was tuned on the validation players so about 2% of normal adult visits are flagged.

We replayed all 240 test visits through both versions: the scores agree at every step to within 10⁻¹³.

### On a detected handoff (D2.4)
The browser stops recording, shows a plain-language stop screen, and ends the session with `reverify = true`. The server then retires the verification, so the player must scan their licence again. No profile is sent.

### Federated learning (D2.3)
At a normal end, the browser sends the saved profile. `app.py` clips each channel to `FL_PROFILE_CLIP`, adds Gaussian noise (`FL_POPULATION_NOISE_STD`, 0.05 in log units), replaces the real counts with a constant, and forwards it to the population FL server, which applies the same privatization again. After every `FL_POPULATION_ROUND_SIZE` (5) summaries, each one is assigned to the nearest of the 60 population slots, and the slot is blended toward it (`FL_POPULATION_BLEND`, 0.35). New sessions receive the updated population.

This is federated learning of the **comparison population**, not of model weights, because the owner profile has no trained weights. Known limits: the noise is added on our server rather than in the browser, the same profile is re-sent after every normal visit, and the alert threshold is not re-tuned as the population changes. In a simulation of up to 2,000 summaries from the test players, detection stayed within 1–3 of 240 visits of the fixed-population result.

### Legacy server-side path
`/api/telemetry/action` scores clicks and bets on the server for sessions **without** an account, learning the owner within the visit (at least 3 rounds and 60 measurements). The current front end always signs players in, so it does not use this path.

### Results
On the 20 held-out test players (160 handoff visits and 80 normal visits), with a profile learned from three earlier visits:

| Measure | Result |
|---|---|
| Handoffs caught | **111 of 160 (69%)** |
| Adult → minor handoffs caught | 25 of 40 |
| Normal visits wrongly flagged | **2 of 80 (2.5%)**; adults 1 of 40 |
| Median time from handoff to alert | 12.8 s |

Learning the owner only within the current visit catches about 1 in 10 handoffs (`evaluate_in_session.py`), because most handoffs happen before enough of the visit has been seen. This is why the app saves the owner profile between visits.

Reproduce with `python -m modelVF.pre_training.evaluate_owner_profile --dataset dataset_tools/output/dataset-longitudinal`, or see one case in two seconds with `python -m modelVF.demo.run_demo`. All data is synthetic, so these numbers show the approach works, not how it would perform with real players.
