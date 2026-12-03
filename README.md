# Prove you're 19+. Nothing more.

**Privacy-first age verification and continuous assurance for online gaming in Ontario.**

Built for CSC398H5 · Project 20: *Digital Identity People Can Trust* · Aligned with UN SDG 16.9 (legal identity for all) and SDG 10.2 (inclusion)

---

## The problem

Online gambling asks you to prove your age once, at sign-up. After that, anyone holding the phone can play.

- Of Canadian young adults (18–29) who gambled in 2025, **23.5% experienced severe gambling-related harm**: lost savings, credit-card debt, and worse mental health (CCSA, 2025).
- Emergency-room visits for gambling disorders in Ontario **almost doubled** after private online betting opened in 2022, and the largest increase was among young men aged 10–29 (Yang, 2026).

Today's fix makes things worse for privacy. Sites upload a photo of your licence, keep it, and hope it never leaks.

## Our answer: two layers of protection, minimal personal data

### 1 · Prove your age once, with a single "yes"
Scan a QR code and snap the **back** of your driver's licence with your phone. We read the barcode in memory, check that you are 19 or older, and issue a **digitally signed credential that says one thing: "19+ — yes."**

- Your photo is **never saved**.
- Your birth date is **never stored and never shared** with the casino.
- The credential holds no name, address or birth date.
- The casino's session only opens after we check the credential's signature, and one check can't be reused to open unlimited sessions.

### 2 · Stay protected while you play
While you play, the casino sends us **only cursor and pointer motion**, never your screen, camera or keystrokes.

- Every telemetry point is **signed with a per-session key**, and the server rejects points with a bad signature or that go back in time.
- Raw motion points are never stored. They are turned into short sliding windows that are **wiped when the session ends**.
- If the session is stopped, play **pauses and you are asked to verify again**. You are never banned.

<!-- Model team: describe how the behaviour model decides when to stop a session, and how it learns over time. -->

## How it feels for a player

| Step | What you do | What we keep |
|---|---|---|
| 1. Start | Scan the QR code on the screen with your phone | A random session code that expires quickly |
| 2. Verify | Take a photo of the back of your licence | Nothing. The photo is read in memory and discarded |
| 3. Get your credential | Wait a few seconds | A signed "19+" credential with no personal details |
| 4. Play | Play as normal | Short-lived motion windows, wiped at the end of the session |
| 5. If play is stopped | Reload and verify again with your licence | Nothing new |

## Who it's for

- **Online casinos and sportsbooks** that need to keep minors out for the whole session, not only at login.
- **Anyone who needs "old enough" rather than full identity**, such as auto dealers, law firms, retailers and hospitality. The selective-disclosure pattern is the same: prove only what the transaction requires.
- **Players** who want to gamble legally without handing their identity to every app.

## Our principles

- **Collect the least.** We need a yes/no answer about age. We do not need your name or address.
- **Explain every step.** Plain-language prompts tell players what is read, what is kept and why.
- **Fail gently.** A stopped session leads to re-verification, not a lockout.
- **Follow the local law.** The legal age comes from the operator's province (19 in Ontario, 18 in Alberta, Manitoba and Quebec), set with one setting.
- **Be honest about limits.** Our credential is a signed "19+" statement, not a cryptographic zero-knowledge proof, and we say so.

## Try it

| macOS / Linux | Windows |
|---|---|
| `./full_startup.sh` | `full_startup.bat` |

One command does everything. It finds or offers to install Python and Node.js, sets up the environment, runs the tests, and starts the API, the federated-learning server and the demo casino. Then it prints the address to open. To test with a real phone on the same Wi-Fi, add `--lan`. To set up only the Python environment, run `python3 setup_venv.py` (or `py -3 setup_venv.py` on Windows).

Technical details for reviewers are in **[technical_notes.md](technical_notes.md)**.

## The team

| Area | Members |
|---|---|
| Minimal-disclosure age credential | Serzh, Hanan |
| Continuous assurance (ML and federated learning) | Muhammad, Hanan |
| Plain-language UX and demo app | Winston, Fares, Muhammad |

---

*This is a course project and proof of concept. It is not a certified identity product and should not be used to make real access decisions without further security review.*