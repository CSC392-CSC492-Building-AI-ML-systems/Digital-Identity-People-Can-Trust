# Synthetic Mines datasets

For the **100-persona, 15-session, variable-round** browser dataset, see
[LONGITUDINAL.md](LONGITUDINAL.md). It covers within-session and cross-session
handoffs, ordinary pauses, frozen-site capture, progress, resume, and training pairs.

The default generator controls **the real React Mines website** using Ghost
Cursor paths and Puppeteer mouse/keyboard input. Personas and decisions are
synthetic; coordinates, event times, typed bet values, and visible game outcomes
are recorded from the browser. Grid preferences stay fixed per account. Bets
are focused, selected, erased, and typed character by character.

The earlier schematic simulator remains available explicitly as
`npm run generate:simulation`. Its old files are marked as legacy simulations;
they are not website recordings.

## Generate and inspect

Use Node 22.12+, an installed Firefox browser, and Python 3.10+. Start the
frontend in one terminal from the repository root:

```bash
cd frontend_ui
npm run dev
```

In another terminal:

```bash
cd dataset_tools
npm ci --ignore-scripts
npm run generate
npm run validate -- output/dataset
cd ..
python dataset_tools/export_features.py dataset_tools/output/dataset
```

The generator refuses to overwrite an existing output directory. To regenerate,
choose a new `--out` path. Seeded persona/decision parameters are repeatable;
real browser timings and the site's crypto-random bomb outcomes are not exactly
repeatable. No Flask server, real account, or driver licence is required: the
automation browser intercepts its own telemetry API requests. The production
app's verification gate is unchanged and synthetic sessions do not enter FL.

The default captures 100 accounts × 6 visits × 6 rounds using two browsers.
This runs in real time and can take hours. Start with a small balanced capture:

```bash
npm run generate -- --out output/browser-trial --limit 2 --sessions 4 --baseline 1 --rounds 3 --workers 2
```

For **100 sessions total**, one for each of the 50 under-19 and 50 adult personas:

```bash
npm run generate -- --single-session-cohort --out output/dataset --workers 4
```

This cohort has 50 unchanged-user controls, 25 same-age operator changes and 25
cross-age changes. Each switch occurs after an initial account-holder segment.
`baseline_cutoff_ms` and `enrollment_cutoffs_ms` identify the historical portion
used for each baseline profile. A single visit per account has no observed
inter-session gap. Gap preferences remain age independent and gap/time-of-day
metadata are explicitly excluded from age-model features in every mode.

To watch the browser type and click, add `--headed --workers 1`. Firefox defaults
to `/usr/bin/firefox`; set `--executable PATH`, or use `--browser chrome` with
the executable path for an installed Chrome/Chromium. `--url` selects the local
Vite URL. Completed sessions are saved as they finish; `manifest.complete` stays
false until the entire requested run succeeds.

```bash
cd dataset_tools
npm run generate -- --out output/experiment-2 --seed 393 --sessions 8 --baseline 3 --rounds 8
```

Run the original frontend (`cd frontend_ui` and `npm run dev` from the repo
root), then open **http://localhost:5173/mines/replay**. This route reuses the
actual Mines game components, including the settings, board, tiles, and results.
Available browser recordings load first through a Vite development
middleware; select a visit, press Play, change speed, or scrub the timeline.
An operator badge displays the separate handoff/age labels.

For another dataset, expand **Open a different dataset folder** and select its
directory. The browser reads those files locally. Website recordings replay in
their original viewport using unmodified cursor coordinates and recorded DOM
snapshots, including intermediate bet typing and result dialogs. The display
scales as a whole to fit your window. Old schematic files are explicitly marked
legacy and their paths are fitted to the game layout for inspection.
Replay is read-only and does not start live telemetry or age verification.

Generated data lives in ignored `dataset_tools/output/`; source code and the
dependency lockfile can be committed separately. The existing root README and
old tests are not required to run this tool.

## Cohort, visits, and handoffs

Defaults produce 100 personas: 50 aged 12–18 and 50 aged 19–70. Every persona has
individual, overlapping speed, path curvature, dwell time, click duration,
betting, error, continuation, and visit parameters. Each visit adds natural
variation. The age boundaries describe this simulated cohort, not all minors
or all adults.

Each account has six visits, six Mines rounds per visit:

| Visits | Operator scenario |
| --- | --- |
| 1–3 | Baseline: account holder only |
| 4 | Later unchanged-user control |
| 5 | Switch to a different persona in the same age group |
| 6 | Switch to a different persona across the age boundary |

Switches happen at a randomly selected round and selection within a visit,
without resetting the wallet, cursor, round, or session clock. Later rounds
use the new operator's betting parameters. Early losses cannot prevent a
scheduled handoff; it occurs in the following round if necessary. Extra visits
randomly mix those three scenarios. Both under-to-adult and adult-to-under
changes are included. Age and operator-change are separate target labels.

Visit timestamps are staggered on a simulated UTC calendar. Store **Mines
session starts and gaps**, not site logins or unrelated browsing. Odd hours are
separate, independently sampled scenarios: the same person can legitimately
return at an unusual time. Three baseline visits only demonstrate the pipeline;
a useful real schedule profile would need substantially more history.

## Sampling and files

The browser reconstruction stream targets **20 ms (50 Hz)**, retaining stationary
coordinates during thinking, holds, and between-round pauses. Every sample has
elapsed `t_ms`, viewport `x/y`, horizontal/vertical velocity, speed, scalar
acceleration, jerk, and movement angle. Derivatives use seconds and CSS pixels;
the first unavailable derivatives are `null`. Browser scheduling causes actual
sample gaps to vary: measured `performance.now()` timestamps are retained rather
than rewritten onto ideal ticks. Add session `start_ms` to `t_ms` for an absolute
synthetic calendar timestamp. `recorded_at` provides the real capture date.

Recording is constrained to the real Mines board, its controls, and game dialog. There
are no samples for headers, registration, licence photos, or other pages.
The existing live frontend is also now scoped to its Mines gameplay region and
result dialog. Its model stream still uses its existing **150 ms** cadence.

| File | Contents |
| --- | --- |
| `manifest.json` | Seed, options, units, sources, assumptions, counts |
| `personas.json` | All 100 synthetic personas, parameters, age labels, fixed splits |
| `sessions.jsonl` | Visit IDs, baseline flag, timestamps, previous gap, layout/viewport |
| `samples/ID.jsonl.gz` | Dense cursor samples and derived kinematics |
| `actions/ID.jsonl` | Pointer down/up/click, bets, settings, decisions, reveals, results |
| `labels/ID.jsonl` | Separate operator timeline, intended-selection truth, bomb layouts |
| `session_labels.jsonl` | Handoff labels, exact switch time, timing-anomaly ground truth |
| `session_metrics.jsonl` | Observed speed/idle/bet/continue/click-gap summaries per visit |
| `baseline_profiles.json` | Per-account summaries fitted only from baseline visits |
| `model_windows/` | Optional shared-model kinematics, split files and units metadata |

The browser driver picks unrevealed tiles without knowing which contain bombs. Bomb
losses are valid outcomes, not misclicks. A selection trial can have an accidental
click in the gap beside the intended tile, followed by a corrective click. Intent
is ground truth in `labels/`; it cannot be inferred just because a round was lost.
The browser records pointer, keyboard, input and DOM snapshot events. Derived
round events use only those visible snapshots. Hidden bomb layouts are not read
or recorded by the browser driver. The old offline simulator stores its own
ground truth layouts separately; those files remain distinguishable by source.

## Model inputs and leakage

Do not feed age, actor IDs, intended targets, bomb layouts, timing-anomaly labels,
persona parameters, baseline flags, or handoff markers into a classifier. Keep
these for grouping/evaluation. `baseline_profiles.json` includes enrollment
session IDs so historical feature calculations remain auditable.

Personas are assigned to **70 training / 10 validation / 20 test**, balanced by
age, before sessions are generated. Replacement actors come from the account's
split. All appearances of one persona stay in that split, including appearances
as someone else's replacement. Do not shuffle individual windows across splits.
Enrollment profiles for a held-out account can be used to test within-person
change detection, but that account must not enter age-model training.

The optional Python exporter resamples at 150 ms, rounds coordinates, skips idle
duplicates, and calls the existing `modelVF/pre_training/features.py` function.
It uses normalized 1920×1080 coordinates and exports 16-step windows, stride 4:
velocity px/ms, acceleration px/ms², jerk px/ms³, angle, log-compressed dt.
These units differ from the dense raw sample derivatives. Windows crossing an
operator change are marked `mixed_operator`; their binary labels are `null` and
should be evaluated separately or excluded from binary training. This is an
exporter, not a change to the existing model training pipeline.

## What the age assumptions mean

[Hertzum and Hornbæk (2010)](https://mortenhertzum.dk/publ/IJHCI2010b.pdf)
studied 12 people in each of the 12–14, 25–33, and 61–69 age groups. The quoted
12.8%/7.6% values are proportions of selection trials with errors, averaged over
mouse and touchpad. They are not per-movement probabilities, and extrapolating
them to all under-19s, all adults, or Mines is unvalidated.

We use those numbers only as configurable centers for an assumed **selection
trial** error distribution, with broad individual overlap. The higher under-19
continuation center (.70 vs .58) is another explicit scenario assumption. Motor
speed, bets, and revisit frequency do not receive age effects. All parameters
live in `personas.mjs`; motion and Mines behavior live in `simulate.mjs`.

Use this data to check reconstruction, feature processing, and handoff scenarios.
Synthetic classification accuracy measures how well a model recovers imposed
generator assumptions; it does not validate real age or identity prediction.
Evaluate unchanged-user drift, same-age changes, cross-age changes, and transitions
separately, and compare age-neutral simulations as a sensitivity check.

```bash
cd dataset_tools
npm run generate -- --age-effects neutral --out output/mines-neutral-392
```

The neutral variant uses the same error and continuation centers for both age
groups while preserving IDs, splits, and independent traits for the same seed.
Scenario parameters describe the default run; the neutral run records its
selected mode and actual persona parameters in its manifest and persona file.

Ghost Cursor source and API: [Xetera/ghost-cursor](https://github.com/Xetera/ghost-cursor).

## Checks

```bash
cd dataset_tools
npm test
npm run validate -- output/dataset
cd ..
python -m unittest dataset_tools.test_export_features -v
```

Validation checks cohort/split balance, monotonic times, recording scope, label
isolation, handoffs, and Mines round outcomes/balances. The generator supports
`--limit 1` for smoke runs; that limits generated accounts but leaves the full
100-person cohort available for replacement selection. Such runs are not a
balanced complete dataset.
