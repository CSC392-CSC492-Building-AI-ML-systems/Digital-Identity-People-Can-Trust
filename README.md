# Prove you're 19+. Nothing more.

**Privacy-first age verification and continuous assurance for online gaming in Ontario.**

Built for CSC398H5 · Project 20: *Digital Identity People Can Trust* · Aligned with UN SDG 16.9 (legal identity for all) and SDG 10.2 (inclusion)

---

## Project Overview

### The problem
Online gambling sites check your age once, at sign-up. After that, anyone holding the device can play. Among Canadian young adults (18–29) who gambled in 2025, **23.5% experienced severe gambling-related harm** (CCSA, 2025), and Ontario emergency-room visits for gambling disorders **almost doubled** after private online betting opened in 2022 (Yang, 2026). Today's age checks also hurt privacy: sites collect a photo of your ID, keep it, and hope it never leaks.

### Our solution
SafeBet is a privacy-first system with two parts that work together:

1. **Minimal-disclosure age check.** The player photographs the **back** of their driver's licence with their phone. The server reads the barcode in memory, checks the player is old enough for the operator's province (19 in Ontario), and issues a **signed credential that says only "19+ — yes"**. The photo and birth date are never stored, and the casino never sees them.
2. **Continuous assurance.** While the player plays, their browser learns **how they usually play**, from click timing and bet sizes, and builds an owner profile from their first three visits. On later visits, every click and bet is compared with that profile and with 60 other players. If play stops looking like the owner, the game **pauses and asks for the licence again**. No one is banned.

### How it fits together
**Sign in → verify age with your phone → play Mines → if a handoff is detected, play pauses → verify again.**

### What it is (and isn't)
- **A proof of concept.** The behaviour model was built and tested on **synthetic** player data, not real people.
- **Not a true zero-knowledge proof.** The credential is a signed "19+" statement. The server sees the birth date for a moment and signs only "19+". A real ZKP is future work.
- **It detects a change of player, not "child-like" behaviour.** Each player is compared with their own usual play, which avoids judging adults with different motor abilities against a single "adult" pattern.

### Built with
Python and Flask (API, age check, model), React, TypeScript and Vite (demo casino and browser-side monitoring), SQLite (accounts: usernames and password hashes only), and NumPy (model evaluation).

## Milestones & Components

Status key: ✅ Done · 🔄 Done, with changes from the proposal · ⚠️ Partly done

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
| **D2.2** Model architecture | A lightweight model that analyses telemetry in the browser | The **owner profile**: each player's typical click hold times, time between clicks and bet size, learned from their first three visits. Later play is compared with the owner and with 60 other players, and evidence builds up until it passes a threshold. It runs in the browser, with a matching Python version for evaluation. | `frontend_ui/src/telemetry/owner-scorer.ts`, `frontend_ui/src/telemetry/local-owner-monitor.ts`, `modelVF/inference/owner_profile.py` | 🔄 A per-player statistical model instead of a neural network (earlier neural models are in `old code/`) |
| **D2.3** Federated learning | Improve the model from gameplay without sending raw interaction logs to a central database | Sessions send a clipped, noised **summary** of their profile, never raw clicks. The FL server blends these into the shared "other players" profiles. | `modelVF/federated_learning/population_fl.py`, `modelVF/federated_learning/population_fl_server.py` | ⚠️ Built and tested, but signed-in sessions (scored in the browser) don't send summaries yet |
| **D2.4** Assurance system | Pause betting, warn, or log out when the model flags a session | When the detector flags a handoff, the game pauses, explains why in plain language, and ends the session. The server then retires the verification, so the player must scan their licence again. | `frontend_ui/src/mines-game.tsx`, `frontend_ui/src/telemetry/use-telemetry.ts`, `app.py` (`/api/session/end`) | ✅ |

### Milestone 3 — Transparent & Plain Language UX
**Component 3: Plain-language experience.** A demo casino that explains each step in plain English.

| Deliverable | What we proposed | What we built | Where | Status |
|---|---|---|---|---|
| **D3.1** Demo gambling program | A working web casino game to test the system in | A Mines game (React and Vite) with sign-in, phone age verification and monitoring built in | `frontend_ui/` | ✅ |
| **D3.2** Plain-language disclosures | Screens that explain what data is collected, where it goes and why | The verification screens explain each step, and a "Data & privacy" page explains what play data is collected and why | `frontend_ui/src/age-verification.tsx`, `frontend_ui/src/mines-data-privacy.tsx` | ✅ |

## How it feels for a player

| Step | What you do | What we keep |
|---|---|---|
| 1. Start | Sign in and scan the QR code with your phone | A username, a password hash and a short-lived verification code |
| 2. Verify | Take a photo of the back of your licence | Nothing. The photo is read in memory and discarded |
| 3. Get your credential | Wait a few seconds | A signed "19+" credential with no personal details |
| 4. Play | Play as normal | A profile of your usual play, saved on this browser |
| 5. If play is paused | Reload and verify again with your licence | Nothing new |

## Who it's for

- **Online casinos and sportsbooks** that need to keep minors out for the whole session, not only at login.
- **Anyone who needs "old enough" rather than full identity**, such as auto dealers, law firms, retailers and hospitality. The selective-disclosure pattern is the same: prove only what the transaction requires.
- **Players** who want to gamble legally without handing their identity to every app.

## Our principles

- **Collect the least.** We need a yes/no answer about age. We do not need your name or address.
- **Explain every step.** Plain-language prompts tell players what is read, what is kept and why.
- **Fail gently.** A paused session leads to re-verification, not a lockout.
- **Follow the local law.** The legal age comes from the operator's province (19 in Ontario, 18 in Alberta, Manitoba and Quebec), set with one setting.
- **Be honest about limits.** Our credential is a signed "19+" statement, not a cryptographic zero-knowledge proof, and we say so.

## Try it

You need Python 3.10 or newer (3.13 recommended). Then run one file:

| macOS / Linux | Windows |
|---|---|
| `python3 full_startup.py` | `py full_startup.py` (or double-click it) |

It does everything else: it checks for Node.js and offers to install it, sets up the environment, runs the tests, and starts the API, the federated-learning server and the demo casino. Then it prints the address to open. Open that address on your computer; your phone scans the QR code it shows, so both need to be on the same Wi-Fi (campus Wi-Fi often blocks this; a phone hotspot works).

Technical details for reviewers are in **[technical_notes.md](technical_notes.md)**. The API for front-end developers is in **[note.md](note.md)**.

## The team

| Area | Members |
|---|---|
| Minimal-disclosure age credential | Serzh, Hanan |
| Continuous assurance (ML and federated learning) | Muhammad, Hanan |
| Plain-language UX and demo app | Winston, Fares, Muhammad |

---

*This is a course project and proof of concept. It is not a certified identity product and should not be used to make real access decisions without further security review.*
