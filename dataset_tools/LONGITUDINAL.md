# Repeated-session Mines recordings

This records the real Mines frontend using Ghost Cursor paths and Puppeteer
mouse/keyboard input. Personas and decisions are synthetic. Browser coordinates,
keystrokes, typed bet values, visible game state and event times are measured.

## Requested cohort

- 100 personas: 50 aged 12–18 and 50 aged 19–70.
- 15 sessions per account: 1,500 total.
- Independently sampled 1–50 rounds per session, with stable persona-specific
  preferences and ordinary visit-to-visit variation.
- First 3 visits enroll the account holder. The following 12 include 4 owner
  controls, 4 session-start replacements, 2 between-round changes and 2 mid-round
  changes, balanced between same-age and cross-age replacements.
- Replacement actors always belong to the account's training/validation/test
  split. Personas and their visits never cross splits.

Seed 393 plans 12,292 rounds (mean 8.19); its realized range is 1–48. The bounded
geometric distribution is an explicit simulation assumption, not a measured
Mines population. Use `--distribution uniform` for a1–50 uniform sensitivity
experiment; it will take substantially longer.

The length sampler does not inspect age or handoff type. A one-round session has
no between-round boundary: planned between-round cases become mid-round cases,
with the fallback recorded in `plan.json`. The visit is never lengthened merely
to make a handoff possible.

## Research limits and study design

[Zhang et al., 2024](https://pmc.ncbi.nlm.nih.gov/articles/PMC11368930/) report a
median 27 bets per online-casino session, with substantial variation between
products. This does not establish the number of Mines rounds in a session, nor
support assuming that most Mines sessions last one or two rounds. The1–50 bound
and short-heavy distribution here are design choices, not empirical calibration.

Repeated visits help evaluate within-person consistency, but1,500 sessions from
100 synthetic personas are still100 independent synthetic identities. They do
not validate age prediction on real people. Future work should test untouched
people/devices and compare the age-neutral generator option. Track false alarms
on ordinary same-user drift as well as detection delay and recall after switches.

## Pauses and labels

`behavior-policy.mjs` draws ordinary thinking time and occasional2–6second
rests for every scenario, including owner-only controls. The policy never reads
age or handoff flags. The browser driver introduces **no special handoff wait**.
Per-visit motor, timing and betting multipliers vary around the actor's persistent
traits. Tests relabel the same traits and verify identical pause draws.

Two targets are deliberately separate:

- `operator_changed`: is the current actor different from the enrolled account
  holder? A session-start replacement has this label from `t_ms=0`.
- `boundary_operator_changed`: did identity change between the preceding visit's
  final actor and this visit's initial actor? Returning to the account holder can
  be a true boundary change while `operator_changed` is false.

The simulator calendar and per-user revisit gaps are metadata only. Neither gaps
nor time of day are supplied to age or handoff predictors. Intent labels, actor
IDs, scenario names and persona parameters are also excluded from predictors.

## Run, progress, interrupt and resume

From the repository root, build the production frontend once:

```bash
cd frontend_ui
npm run build
cd ../dataset_tools
npm run generate:longitudinal -- --out output/dataset-longitudinal --workers 4
```

Capture freezes that production build into `site_assets/` and serves it through a
private local server. Vite/HMR changes cannot reload an active recording. The
normal app's age-verification gate is unchanged; only the isolated automation
browser intercepts its own telemetry API so synthetic sessions never reach FL.

At the earlier measured12seconds per round, the default plan needs roughly10hours
with4browsers; ordinary rests and machine load can make it longer. It should be
run as a long process. The old `output/dataset/` stays intact.

`manifest.json` reports completed counts and status. `plan.json` persists every
visit length and operator assignment before recording. `records/` contains
committed metadata and SHA256 checksums for each completed session's artifacts.
A process lock prevents two jobs from writing the same dataset. Ctrl+C/TERM stops
at the next short action/pause boundary; an interrupted visit is recorded again.

Read progress without opening a large data file:

```bash
npm run status -- output/dataset-longitudinal
```

To prepare only the full schedule without opening browsers, add `--plan-only`.
Such a dataset has status `planned` and zero recordings. Start it later using the
same plan options with `--resume` and without `--plan-only`.

Resume using the same plan options:

```bash
npm run generate:longitudinal -- --out output/dataset-longitudinal --workers 4 --resume
```

Completed recordings are hash-checked and skipped. A changed recorder/pause-policy
digest or changed plan is rejected. The preserved website snapshot is reused.

While recording, audit committed sessions with:

```bash
npm run validate -- output/dataset-longitudinal --partial
```

After all recordings finish, the runner validates and exports automatically.
`status: ready` means validation and feature export succeeded; `complete` alone
means all raw recordings are present and postprocessing may still be running.
Errors are reported in `last_error`; resume also retries postprocessing.

## Output and replay

Each session uses filenames such as `persona_001_session_01.jsonl.gz` through
`persona_001_session_15.jsonl.gz`, with matching actions and labels. Multiple rounds
are stored inside each session and identified by the zero-based `round` field.

In `/mines/replay`, choose the longitudinal dataset, then a persona and session.
The dataset selector also exposes partial captures. It reads only committed
recordings; refresh to update the available visit list. Actor and boundary badges
distinguish within-session switches from changes since the previous session.

The existing raw folders and summaries remain. Additional artifacts are:

| Artifact | Meaning |
| --- | --- |
| `plan.json` | Lengths, operators, modes, fallbacks and split assignments |
| `records/` | Per-session commit records and artifact checksums |
| `site_assets/`, `site.json` | Frozen real frontend and its SHA256 digest |
| `validation.json` | Completed dataset audit |
| `model_windows/` | Shared16×5 kinematic windows at150ms |
| `model_pairs/` | Later windows paired with strictly earlier enrolled-owner windows |
| `boundary_pairs/` | Previous visit's final window paired with current visit's initial window |

Owner-baseline pairs and boundary pairs represent different tasks. Their metadata
describes labels and skipped cases. Genuine short visits are retained raw even
if they lack a complete16-step moving window. Missing baseline or transition
windows are reported rather than fabricated. A shorter-window model or observable
action summaries may be appropriate for those cases.

## Checks

```bash
npm test
cd ..
python3 -m unittest dataset_tools.test_export_longitudinal_features dataset_tools.test_export_features -v
```
