# Prove you're 19+. Nothing more.

**Privacy-first age verification and continuous assurance for online gaming in Ontario.**

Built for CSC398H5 · Project 20: *Digital Identity People Can Trust* · Aligned with UN SDG 16.9 (legal identity for all) and SDG 10.2 (inclusion)

> **Generative AI use:** We utilized Generative AI for comparing and checking the viability of our ideas. We also used it to write a substantive amount of this writeup.

### For TAs: how to use this README

| Section | What it covers | Use it to |
|---|---|---|
| [Project Overview](#project-overview) | The problem, our solution and its limits | Understand what the project set out to do |
| [Milestones & Components](#milestones--components) | Each proposed deliverable, what we built, where it is, and its status | Check that we did what we said we would |
| [Setup and running](#setup-and-running) | Requirements, the one-command launcher, and manual setup | Get the project running |
| [Configuration](#configuration) | Every setting: legal age, ports, thresholds, keys | Change or check how it's configured |
| [Testing](#testing) | Automated tests, a 2-second model demo, and in-app steps for each component | Test each component and compare against the expected results |
| [Team and contributions](#team-and-contributions) | Who built what, and each person's git names | Match the commit history to each member |

**Fastest path:** run `python3 full_startup.py`, then follow the [Quick check](#quick-check-run-all-automated-tests) table and run `python -m modelVF.demo.run_demo`.

---

## Project Overview

### The problem
Online gambling sites check your age once, at sign-up. After that, anyone holding the device can play. Among Canadian young adults (18–29) who gambled in 2025, **23.5% experienced severe gambling-related harm** (CCSA, 2025), and Ontario emergency-room visits for gambling disorders **almost doubled** after private online betting opened in 2022 (Yang, 2026). Today's age checks also hurt privacy: sites collect a photo of your ID, keep it, and hope it never leaks.

### Our solution
SafeBet is a privacy-first system with two parts that work together:

1. **Minimal-disclosure age check.** The player photographs the **back** of their driver's licence with their phone. The server reads the barcode in memory, checks the player is old enough for the operator's province (19 in Ontario), and issues a **signed credential that says only "19+ — yes"**. The photo and birth date are never stored, and the casino never sees them.
2. **Continuous assurance.** While the player plays, their browser learns **how they usually play**, from click timing and bet sizes, and builds an owner profile from their first three visits. On later visits, every click and bet is compared with that profile and with 60 other players. If play stops looking like the owner, the game **pauses and asks for the licence again**. No one is banned. Through **federated learning**, each normal visit also sends a noised summary of the player's profile (never raw clicks), which improves the shared group of "other players" everyone is compared with.

### How it fits together
**Sign in → verify age with your phone → play Mines → if a handoff is detected, play pauses → verify again.**

### What it is (and isn't)
- **A proof of concept.** The behaviour model was built and tested on **synthetic** player data, not real people.
- **Not a true zero-knowledge proof.** The credential is a signed "19+" statement. The server sees the birth date for a moment and signs only "19+". A real ZKP is future work.
- **It detects a change of player, not "child-like" behaviour.** Each player is compared with their own usual play, which avoids judging adults with different motor abilities against a single "adult" pattern.

### Built with
Python and Flask (API, age check, model), React, TypeScript and Vite (demo casino and browser-side monitoring), SQLite (accounts: usernames and password hashes only), and NumPy (model evaluation).

## Milestones & Components

Status key: ✅ Done · 🔄 Done, with changes from the proposal

### Milestone 1 — ZKP Age Verification
**Component 1: Minimal-disclosure age credential.** Prove a player is old enough without giving the casino any personal details.

| Deliverable | What we proposed | What we built | Where | Status |
|---|---|---|---|---|
| **D1.1** Client side of the ZKP | A wallet on the player's device that generates a zero-knowledge proof of 19+ | The phone photographs the back of the licence. The server reads the barcode in memory, checks the age against the province's legal age, and signs a "19+" credential. The photo is discarded. | `zkp/user_identaty_util.py`, `zkp/zkp_util.py`, `frontend_ui/src/age-verification.tsx` | 🔄 A signed attestation made on our server, not a client-side ZKP |
| **D1.2** Server that checks the proof at login | Verify the proof before opening a session | Before opening a monitored session, the API checks the credential's signature. A verification expires after 10 minutes and can only open a limited number of sessions. | `app.py` (`/api/session/start`) | ✅ |
| **D1.3** Account creation | Onboard new users with cryptographic credentials instead of ID photo uploads | Register and log in with a username and password (only a password hash is stored). Each age verification is tied to the signed-in account. | `auth_db.py`, `app.py` (`/api/auth/*`), `frontend_ui/src/lib/auth.ts`, `frontend_ui/src/main.tsx` | 🔄 Password accounts plus a licence check, instead of credential-based onboarding |

### Milestone 2 — Behaviour Federated Learning ML Model
**Component 2: Continuous assurance.** Notice when the person playing is no longer the account owner, and ask them to verify again.

| Deliverable | What we proposed | What we built | Where | Status |
|---|---|---|---|---|
| **D2.1** Dataset | Telemetry showing how adults and minors use the app | A synthetic Mines dataset: 100 players with 15 visits each (1,500 visits), recorded in a real browser by scripted agents. Each visit is labelled with whether, when and how the player changed. | `dataset_tools/output/dataset-longitudinal/` | ✅ |
| **D2.2** Model architecture | A lightweight model that analyses telemetry in the browser | The **owner profile**: each player's typical click hold times, time between clicks and bet size, learned from their first three visits. Later play is compared with the owner and with 60 other players, and evidence builds up until it passes a threshold. It runs in the browser, with a matching Python version for evaluation. | `frontend_ui/src/telemetry/owner-scorer.ts`, `frontend_ui/src/telemetry/local-owner-monitor.ts`, `modelVF/inference/owner_profile.py` | ✅ |
| **D2.3** Federated learning | Improve the model from gameplay without sending raw interaction logs to a central database | At the end of each normal visit (not one stopped for a handoff), the browser sends the player's saved **profile summary**, never raw clicks. The server clips it and adds noise, and the FL server blends batches of 5 into the shared "other players" profiles that new sessions use. | `frontend_ui/src/telemetry/use-telemetry.ts`, `app.py` (`/api/session/end`), `modelVF/federated_learning/population_fl.py`, `modelVF/federated_learning/population_fl_server.py` | 🔄 Shares noised profile summaries to improve the comparison group, rather than training model weights. Noise is added on our server, not yet in the browser. |
| **D2.4** Assurance system | Pause betting, warn, or log out when the model flags a session | When the detector flags a handoff, the game pauses, explains why in plain language, and ends the session. The server then retires the verification, so the player must scan their licence again. | `frontend_ui/src/mines-game.tsx`, `frontend_ui/src/telemetry/use-telemetry.ts`, `app.py` (`/api/session/end`) | ✅ |

### Milestone 3 — Transparent & Plain Language UX
**Component 3: Plain-language experience.** A demo casino that explains each step in plain English.

| Deliverable | What we proposed | What we built | Where | Status |
|---|---|---|---|---|
| **D3.1** Demo gambling program | A working web casino game to test the system in | A Mines game (React and Vite) with sign-in, phone age verification and monitoring built in | `frontend_ui/` | ✅ |
| **D3.2** Plain-language disclosures | Screens that explain what data is collected, where it goes and why | The verification screens explain each step, and a "Data & privacy" page explains what play data is collected and why | `frontend_ui/src/age-verification.tsx`, `frontend_ui/src/mines-data-privacy.tsx` | ✅ |

## Setup and running

### Requirements
- **Python 3.10 or newer** (3.13 recommended), from [python.org](https://www.python.org/downloads/). On Windows, tick "Add python.exe to PATH" during install.
- **Node.js 20 or newer.** The launcher offers to install it if it's missing. The front-end tests need 22.18 or newer.
- **For the age check:** a phone on the same Wi-Fi as the computer, and a driver's licence with a barcode on the back.

### Option A: one command (recommended)

| macOS / Linux | Windows |
|---|---|
| `python3 full_startup.py` | `py full_startup.py` (or double-click the file) |

It:
1. checks for Node.js, and offers to install it if needed
2. creates the Python environment (`.venv`) and installs `requirements.txt`
3. installs the front end's packages (`npm ci`)
4. runs the age-check tests
5. starts the federated-learning server, the API and the demo casino
6. prints the address to open

**Open the "Open this" address on the computer.** The QR code for the phone appears there. If campus Wi-Fi blocks the phone from reaching the computer, use a phone hotspot. Logs go to `logs/`. **Press Ctrl+C to stop everything.**

| Option | What it does |
|---|---|
| `--local` | Only this computer can connect (the phone can't scan the QR code) |
| `--skip-tests` | Skips the age-check tests at startup |
| `--recreate-venv` | Rebuilds `.venv` from scratch |

### Option B: manual setup
Run from the repository root.

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
(cd frontend_ui && npm ci)
```

**Windows:**
```bat
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
cd frontend_ui && npm ci && cd ..
```

Then start each service in its own terminal (activate `.venv` in each Python one):

| Service | Command | Port |
|---|---|---|
| API | `python -m flask --app app run --port 5432` | 5432 |
| Federated-learning server (optional; without it the API uses the built-in population) | `python modelVF/federated_learning/population_fl_server.py` | 5433 |
| Demo casino | `cd frontend_ui && npm run dev -- --host` | 5173 (or the next free port) |

Open the **Network** address that the demo casino prints, so the phone can reach it too.

**If a port is taken:** change it in `modelVF/configs.py` (`APP_SERVER_PORT`, `FL_SERVER_PORT`). If you change the API port, also change the `/api` proxy in `frontend_ui/vite.config.ts`, which points to 5432. On macOS, PostgreSQL often uses 5432.

## Configuration

| Setting | Where | Default | What it does |
|---|---|---|---|
| `OPERATOR_PROVINCE` | Environment variable (read in `zkp/config.py`) | `ON` | Sets the legal age from the operator's province: 19 in most provinces, 18 in `AB`, `MB` and `QC` |
| `CREDENTIAL_TTL_SECONDS` | `zkp/config.py` | 30 minutes | How long a "19+" credential stays valid |
| `USE_W3C_VC` | `zkp/config.py` | `True` | Issues the credential in the W3C Verifiable Credential format |
| `ZKP_ISSUER_PRIVATE_KEY_PEM` or `ZKP_ISSUER_KEY_PATH` | Environment variables | Key created at `zkp/keys/issuer_private.pem` on first run | Uses your own signing key. The generated key is never committed. |
| `VERIFICATION_TTL_SECONDS` | `modelVF/configs.py` | 10 minutes | How long one age verification can be used to start sessions |
| `APP_SERVER_PORT`, `FL_SERVER_PORT` | `modelVF/configs.py` | 5432, 5433 | Ports for the API and the federated-learning server |
| `OWNER_ALERT_THRESHOLD` | `modelVF/configs.py` | 5.29 | Score at which play is paused. Tuned so about 2% of normal adult visits are flagged. |
| `OWNER_ENROLMENT_BETS` | `modelVF/configs.py` | 5 | Bets a visit needs before it counts towards learning the owner |
| `ENROLLMENT_VISITS` | `frontend_ui/src/telemetry/local-owner-monitor.ts` | 3 | Visits used to learn the owner's profile |
| `OWNER_POPULATION_PATH` | `modelVF/configs.py` | `modelVF/owner_population.json` | Profiles of 60 other players (no identities) that the owner is compared with |
| `FL_POPULATION_*`, `FL_PROFILE_CLIP` | `modelVF/configs.py` | — | Federated learning: how many summaries per round, how much noise, and how they are blended |

Accounts are stored in `data/safebet.db` (usernames and password hashes only). It's created on first run and is not committed.

**Example, using Alberta's legal age of 18:** `OPERATOR_PROVINCE=AB python3 full_startup.py` on macOS/Linux, or `set OPERATOR_PROVINCE=AB` then `py full_startup.py` on Windows.

## Testing

### Before you start
Set up the project first (see **Setup and running**). Run every command below from the repository root, inside the project environment:
  - macOS/Linux: `source .venv/bin/activate`
  - Windows: `.venv\Scripts\activate`

### Quick check: run all automated tests

| Command | What it checks | Expected result |
|---|---|---|
| `python -m unittest zkp.tests.zkp_util_test zkp.tests.user_identaty_util_test -v` | Component 1: the age check | `Ran 10 tests … OK` |
| `python -m unittest discover -s modelVF/tests -v` | Component 2: the model, the server routes, federated learning and the demo | `Ran 28 tests … OK` |
| `cd frontend_ui && npm run test:telemetry` | Component 2 in the browser: click measurements, the saved owner profile, and what is sent at the end of a visit | `pass 6`, `fail 0` |
| `cd frontend_ui && npm run build` | Component 3: the demo casino type-checks and builds | `✓ built` |

### Component 1 — Age credential

**Automated tests** (`zkp/tests/`) check that the system:
- reads the licence barcode, and rejects barcodes with missing fields or unsupported documents
- works out the age correctly
- issues a signed "19+" credential (both formats) and **refuses to issue one for anyone under the legal age**
- rejects a credential that has been tampered with or signed with the wrong key

**In the app** (you need a phone and a driver's licence with a barcode on the back, as used in Canada and the US):
1. Start the app with `full_startup.py` and open the address it prints.
2. Click **Get Started** and **Register** an account.
3. Scan the QR code with your phone (on the same Wi-Fi; a phone hotspot works if campus Wi-Fi blocks it) and photograph the **back** of the licence.
   - **Tip:** hold your phone in **portrait mode** (upright) when you take the photo. The barcode is read more reliably that way.
4. **Expected:** the computer shows that you are verified, and you can open the Mines game. Someone under the legal age sees the failure screen instead. The photo and birth date are not stored.

### Component 2 — Continuous assurance (the owner-profile model)

**1. Watch the model catch a handoff (about 2 seconds, no licence or browser needed):**
```bash
python -m modelVF.demo.run_demo
```
It takes a player the model never saw while it was built, learns them from their first three visits, then replays two of their later visits:
- **They play alone:** the score stays under the alert level (5.29), so play continues.
- **A 12-year-old takes over:** the score passes 5.29 a few clicks later, and the game is paused.

It ends with the totals for all test players. To see another player, add `--player persona_023`. A wrong name lists the valid ones.

**2. Reproduce the reported results:**
```bash
python -m modelVF.pre_training.evaluate_owner_profile --dataset dataset_tools/output/dataset-longitudinal
```
The `test` line shows `"all_handoffs": {"visits": 160, "alerts": 111}` (69% of handoffs caught) and `"unchanged": {"visits": 80, "alerts": 2}` (2.5% of normal visits flagged). This is performed on test data, which the model never saw when trained, and is thus objective.

**3. Automated tests** (`modelVF/tests/` and `frontend_ui/tests/`) check that:
- the browser measures clicks and bets exactly as the training data did
- a saved owner is scored on their next visit, and profiles are kept separate for each account
- the same player passes and a different player is stopped
- forged, replayed or malformed messages are refused
- a detected handoff retires the age verification, so the player must scan again
- federated learning removes real counts and adds noise before sharing, and blends summaries into the shared "other players" profiles
- a normal visit end sends the saved profile to federated learning, and a visit end without a saved profile sends nothing

**4. In the app:**
1. Sign in and verify your age (Component 1).
2. Play **at least 5 bets**, then **reload the page**. Each page load is one visit. Do this for **three visits** on the same browser and account. Your profile is then saved: in the browser's developer tools, under *Application → Local Storage*, you'll see a key ending in `:profile`.
3. On the **fourth visit**, hand the game to someone else, or play very differently (for example much bigger bets and slower clicks).
4. **Expected:** play pauses with **"Possible account handoff detected"** and asks you to verify your age again.

If it asks you to verify again before the fourth visit, scan your licence again. This happens because one verification only lasts 10 minutes and a limited number of page loads. Your saved profile stays in the browser.

> **Try it yourself:** feel free to play around locally and see whether you get caught. Once your three learning visits are saved, start a new visit and play a few normal bets. Then change how you play: click faster or slower, hold the mouse button down longer, or bet a much bigger or smaller share of your balance. The bigger and more consistent the change, the sooner play pauses. If you keep playing the way you did in your first three visits, it should usually keep going (in testing, about 1 normal visit in 40 was wrongly paused).
>
> **Keep in mind:** the model was built and tuned on **synthetic** players, so it may react differently to a real person playing by hand. Trying it yourself shows the full flow working end to end. The main evidence of how well the model performs is the evaluation on held-out test players and the demo script above.

### Component 3 — Demo casino and plain-language screens

**In the app:**
1. **Sign-in and registration screens:** create an account and log in.
2. **Verification screens:** each step explains what is read and what is kept.
3. **Mines game:** choose a bet, grid and number of bombs, reveal tiles and cash out.
4. **"Data & privacy"** (bottom-right of the game, opens in a new tab): explains in plain language what play data is collected and why.
5. **Stop screens:** when play is paused, the screen says why and how to continue.

**Automated:** `cd frontend_ui && npm run build` type-checks and builds the whole front end.

## Team and contributions

Some members committed under more than one git name. This table maps them, so the commit history can be matched to each person.

| Member | Git names | Main contributions |
|---|---|---|
| **Serzh** | `serjgalstyan` | Initial project structure. Milestone 1 age credential (`zkp/`): licence barcode reading, age check, signed "19+" credential and issuer key. The Flask backend (`app.py`). The one-command launcher (`full_startup.py`) and technical notes. |
| **Hanan** | `TheChove` | Milestone 2 models: the first logistic-regression and neural-network models, the gameplay MLP and the cursor CNN (now in the git history), and the final **owner-profile model** with its evaluation (`modelVF/`). The browser's click and bet telemetry and the on-device owner monitoring. The demo script (`modelVF/demo/`) and this README. |
| **Muhammad** | `HashimChaudhry786` | D2.1 dataset and the Mines dataset (`dataset_tools/`). User accounts (`auth_db.py`). D2.4 assurance: stop screens and re-verification. Population federated learning (`modelVF/federated_learning/`). |
| **Winston** | `winstonh8` | The telemetry client: HMAC signing, session API and message queue. Connecting the front end to the backend. Starting sessions from phone verification. |
| **Fares** | `Hansunkekes` | The base front-end UI, the driver's-licence scanning screens, and the Mines "Data & privacy" page. |

---

*This is a course project and proof of concept. It is not a certified identity product and should not be used to make real access decisions without further security review.*
