# Technical notes

*Written by the team for the course TA / marker.*

This document covers how we built the system, how to run and test it, and how data moves through it from launch to shutdown. It also maps the work to our proposal deliverables and is candid about where we changed course.

---

## 1. System overview

We built two layers:

1. **A minimal-disclosure age credential.** A one-time document check turns the PDF417 barcode on the back of a Canadian driver's licence into a signed "19+" credential. We read only the date of birth, only in memory, and never write the photo or the date to disk.
2. **Continuous assurance.** During play, the client streams HMAC-signed pointer samples. `app.py` checks each sample, converts it to a feature vector, keeps a sliding window per session, and asks the behaviour model to score the window. When the model says stop, `app.py` stops the session and tells the client. The client is responsible for stopping play and asking for ID again.

```mermaid
flowchart TD
    FE["frontend_ui (third-party demo)<br/>age-verification.tsx · mines-game.tsx · telemetry/*"]
    APP["app.py<br/>Flask API"]
    subgraph ZKP["zkp/"]
        UIU["user_identaty_util.py<br/>extract_identity_from_image()"]
        ZU["zkp_util.py<br/>load_or_create_issuer_key() · create_zkp() · check_zkp()"]
        ZC["config.py<br/>OPERATOR_PROVINCE → LEGAL_AGE · USE_W3C_VC"]
        KEY[("keys/issuer_private.pem<br/>keys/issuer_public.pem")]
    end
    subgraph MVF["modelVF/ (model sub-team)"]
        CFG["configs.py"]
        FEAT["pre_training/features.py"]
        INF["inference/inference_engine.py"]
        FL["federated_learning/fl_server.py"]
    end

    FE -- "HTTP /api/*" --> APP
    APP --> UIU
    APP --> ZU
    APP --> CFG
    APP --> FEAT
    APP --> INF
    UIU --> ZC
    ZU --> ZC
    ZU --> KEY
    INF -.-> FL
```

Solid arrows are imports and calls in our code. The `modelVF/` boxes show only the files `app.py` depends on.

### Import mechanics

`app.py` adds four directories to `sys.path`: the project root, `modelVF/`, `modelVF/inference/` and `modelVF/pre_training/`. That is why its imports are flat:

| Import in `app.py` | Resolves to |
|---|---|
| `from zkp import user_identaty_util, zkp_util` | `zkp/` (namespace package; no `__init__.py`) |
| `import configs as cfg` | `modelVF/configs.py` |
| `from features import compute_kinematic_step` | `modelVF/pre_training/features.py` |
| `from inference_engine import ...` | `modelVF/inference/inference_engine.py` |

Both `zkp` modules use `from . import config`, which resolves to `zkp/config.py`. That is a different file from `modelVF/configs.py`.

---

## 2. Repository map

| Path | What it is | Status |
|---|---|---|
| `app.py` | Flask API: verification sessions, telemetry sessions, calls into the model | Final |
| `zkp/zkp_util.py` | Issuer key, nonce, age check, ECDSA P-256 signing, W3C VC wrapping, verification | Final |
| `zkp/user_identaty_util.py` | Image → PDF417 → AAMVA date of birth (web path); legacy desktop scanner | Final |
| `zkp/config.py` | Province age table, `OPERATOR_PROVINCE`, `LEGAL_AGE`, credential TTL, key path | Final |
| `zkp/keys/` | Issuer keypair, created on first run (**git-ignored**) | Generated |
| `zkp/tests/` | `zkp_util_test.py`, `user_identaty_util_test.py` | Final |
| `modelVF/` | Behaviour model, training pipeline and federated learning | Model sub-team |
| `frontend_ui/` | React + Vite demo casino ("Mines"), verification screen, telemetry client | Third party, fixed |
| `full_startup.py` | Cross-platform launcher that builds `.venv` and the UI, starts all services, and stops them | Final |
| `full_startup.sh` / `full_startup.bat` | Thin launchers for macOS/Linux and Windows | Final |
| `third_party_integration_plan.md` | Changes we are asking the client team to make | Final |
| `old code/` | Earlier ML prototype and persona generator | Not used |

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
- Runs `npm ci` in `frontend_ui/`. It always reinstalls, because the committed `node_modules` contains macOS-only binaries.
- Runs the `zkp` unit tests. Failures are logged and the launch continues.
- If the trained model file `modelVF/network_model.pt` is missing, runs the model sub-team's pre-training pipeline to create it.
- Starts the FL server, the Flask API (with the debugger and reloader **off**) and Vite, each in its own process group with its own log.
- Smoke-tests the API, prints the URLs, then watches the services.
- On Ctrl+C, a closed terminal, or any service crashing, it stops the whole process tree. On Windows it uses `taskkill /T`; on macOS/Linux it signals the process group. If it fails in a double-clicked Windows window, it waits for Enter so the error can be read.

## 4. Program lifecycle: from launch to shutdown

This is everything the program does from the moment the launcher runs until it stops, and what it writes where.

```mermaid
flowchart TD
    L["Launcher (.sh / .bat)<br/>find or install Python + Node"] --> S["full_startup.py<br/>create .venv, pip install"]
    S --> N["npm ci<br/>frontend_ui/node_modules"]
    N --> T["Unit tests<br/>logs/tests.log"]
    T --> M{"network_model.pt<br/>exists?"}
    M -- no --> P["Model pre-training<br/>(model sub-team)"]
    M -- yes --> F
    P --> F["Start FL server"]
    F --> A["Start Flask API<br/>import app.py: load model, issuer key"]
    A --> V["Start Vite (demo UI)"]
    V --> R["Running: serve users (§5)"]
    R --> X["Ctrl+C / terminal closed / crash"]
    X --> K["Stop every process tree<br/>all in-memory state is gone"]
```

| # | Stage | What happens | Written to disk | Held in memory | Removed when |
|---|---|---|---|---|---|
| P1 | Launcher | Checks for Python and Node; offers to install them | System installs (only if accepted) | — | Never (system software) |
| P2 | Python environment | `full_startup.py` builds `.venv` and installs packages | `.venv/`, pip cache | — | When you delete `.venv/` |
| P3 | `npm ci` | Installs UI packages | `frontend_ui/node_modules/` | — | Each run replaces it |
| P4 | Unit tests | Runs `zkp` tests | `logs/tests.log` | — | Overwritten next run |
| P5 | Model check | Rebuilds the model only if missing | | | |
| P6 | FL server | | `logs/fl_server.log` | | |
| P7 | Flask import of `app.py` | Loads the model; `load_or_create_issuer_key()`; empty `verification_sessions` / `active_sessions` | First run only: `zkp/keys/issuer_private.pem` (mode 600) and `issuer_public.pem` | Model, issuer key, two empty session dictionaries | Memory at shutdown; key files kept (they must persist so existing credentials stay verifiable) |
| P8 | Vite | Serves the demo UI | `logs/frontend.log` | — | At shutdown |
| P9 | Running | Handles users (§5) | `logs/app.log`: one access line per request (client IP, method, path, status). Paths include short-lived verification session IDs. **No request bodies and no personal data** | Sessions (§5) | Per §5 |
| P10 | Shutdown | Ctrl+C, terminal closed (SIGHUP), SIGTERM, or a service crash | — | **All** verification and telemetry sessions, HMAC secrets and per-session model copies are discarded | Immediately |

After shutdown, `app.py` and `zkp/` leave only `.venv/`, `node_modules/`, `logs/` and `zkp/keys/` on disk. None of these contain identity data. The access log contains client IP addresses, which can count as personal information under PIPEDA, so we recommend deleting `logs/` after grading.

<!-- Model team: list what modelVF/ writes to disk (model files, training data, logs) and when it is removed. -->

---

## 5. User lifecycle

A player verifies once on their phone, plays on the desktop, and leaves. This is what we hold at each stage:

| Stage | What we hold | Removed |
|---|---|---|
| Verify | The licence photo and the date of birth, in memory only | Photo zeroed as soon as the barcode is read; date of birth dropped after the age decision |
| Verified | A signed "19+" credential with no personal details | When the verification expires, or when the session is stopped |
| Play | A per-session HMAC key and a sliding window of motion features (raw samples are not stored) | When the session ends or is stopped |
| Model updates | | |
| Stopped | Nothing new | The session and its verification are deleted, so the player must verify again |

An under-age licence never produces a credential. Session limits and reloads are covered in §8.

<!-- Model team: fill in the "Model updates" row. -->

---

## 6. API reference (fixed contract)

The request and response shapes are fixed because the client cannot change. Behaviour notes reflect our local improvements.

| Method & path | Body | Success | Errors |
|---|---|---|---|
| `POST /api/verification/sessions` | none | `201 {session_id, expires_in}` | — |
| `GET /api/verification/sessions/<id>` | none | `200 {status, proof, error}` | `404` expired, unknown or retired |
| `POST /api/verification/sessions/<id>/document` | multipart, field `document` (JPEG/PNG/WebP) | `200 {status:"verified", proof}` | `400`, `403 underage`, `409`, `413`, `422`, `500`, `503` (below) |
| `POST /api/session/start` | `{verification_session_id}` | `200 {message, user_id, hmac_secret, zkp_proof, fl_round}` | `403` missing, expired, retired, not verified, credential invalid, or start limit reached |
| `POST /api/telemetry/submit` | `{user_id, x, y, timestamp, signature, width, height}` | `200 {message:"pass"}` | `401` unknown or replaced session; `403` signature mismatch, non-positive Δt, superhuman velocity, model stop (with `reason`, `prob_minor`, `prob_handoff`), or session already stopped |
| `POST /api/session/end` | `{user_id}` (optionally `timestamp`, `signature`; see plan). A JSON body sent as `text/plain` (`navigator.sendBeacon`) is also accepted | `200 {message, federated_update}` | `404` unknown, or bad signature |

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

**Telemetry signature:**

```
HMAC-SHA256(key = hmac_secret, msg = f"x:{x}|y:{y}|ts:{timestamp}")
```

The hex digest is compared with `hmac.compare_digest`.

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

Anyone holding the published `issuer_public.pem` can verify a credential offline with `check_zkp(<id after "urn:did:user:">, proof.challenge, credential, issuer_public_pem)`. That checks the signature and the expiry. Section D of `third_party_integration_plan.md` gives the same steps for the client's backend.

### Verification at login (D1.2)

When a credential is issued, we keep `proof_user_id` and `proof_nonce` on the server. `/api/session/start` calls `check_zkp(proof_user_id, proof_nonce, credential, ISSUER_PUBLIC_PEM)` against the **pinned issuer key**, never against the key embedded in the credential. It rejects a credential that is expired, tampered with, or signed by another key.

### One verification, one live session

- Each verification opens one telemetry session at a time. A repeated start replaces the previous session, up to six starts, and only within the verification's TTL.
- A stop deletes the verification, so the next session needs a fresh licence check. A normal end keeps it until its TTL, because the client ends its session on every reload.
- Telemetry `user_id`s are now 128-bit (32 hex characters) instead of 64-bit, which makes them impractical to guess.

### Terminology

The module is named `zkp`, but the mechanism is a **minimal-disclosure signed attestation**. Our server sees the date of birth for a moment and signs only "19+". The relying party learns nothing more, so the privacy outcome matches our proposal. It is still not a zero-knowledge proof in the cryptographic sense. A true ZK design, such as BBS+ signatures with a range proof or a zk-SNARK, is our main item of future work.

---

## 9. Continuous assurance

### How `app.py` calls the model

| Function | Called from | Arguments | Returns |
|---|---|---|---|
| `load_model()` | import of `app.py` | — | `(model, mean, std)` |
| `sync_from_fl_server(model, mean, std)` | each `/api/session/start` | **deep copies** of the current shared model | `(model, mean, std, fl_round)` |
| `compute_kinematic_step(x, y, ts, last_x, last_y, last_ts, last_v, last_a, width=, height=)` | each telemetry sample | sample + carried state | `(feat_vec, new_state, status)` |
| `evaluate_session_window(model, mean, std, session)` | when the window is full | **the session's own model copy** | `{action, reason, prob_minor, prob_handoff}` |
| `push_dp_delta_to_fl_server(session)` | every `DP_FLUSH_WINDOW_INTERVAL` windows, on replacement, and at end | session dict | FL status |

**Model copy per session.** Previously, every session start replaced the global model, so other players' sessions switched models halfway through a window. Now we sync a deep copy under a lock and replace the shared model only when the FL round changes. Each session keeps a reference to the model it started with. This works whether `sync_from_fl_server` updates