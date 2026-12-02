# Experimental gameplay branch

`CombinedScorer` is an optional-input inference facade, not a jointly trained
multimodal model. Its two checkpoints are independent. It never treats an
unavailable modality as a zero-risk prediction and does not combine scores
into a decision. The production Flask inference and federated learning paths
remain unchanged.

## Train and evaluate

Run from the repository root with the project Python environment activated:

```bash
python -m modelVF.pre_training.train_gameplay
python -m modelVF.pre_training.evaluate_gameplay --split validation --synthetic-seed 102 --sweep --max-normal-alerts 30 --max-pre-alerts 2
python -m modelVF.pre_training.evaluate_gameplay --split test --synthetic-seed 103
python -m modelVF.pre_training.evaluate_combined --split test --threshold 0.65
```

Gameplay training requires the original synthetic `sessions.csv` and
`handoff_sessions.csv` under `machine_learning/data/`, or an explicit
`--data-dir`. The combined evaluator also requires TACD. Gameplay training
saves to `modelVF/gameplay_model.pt`, separately from the existing
`modelVF/network_model.pt` cursor checkpoint. The current default adds 3,400
independent synthetic training sessions (seed 101) and uses 15 derived values.
The previous 12-value checkpoint is preserved in `modelVF/gameplay_model_legacy.pt`.

## Inference interface

```python
from modelVF import configs as cfg
from modelVF.inference.combined_inference import CombinedScorer

scorer = CombinedScorer.from_checkpoints(
    cursor_path=cfg.DEFAULT_CHECKPOINT_PATH,
    gameplay_path=cfg.GAMEPLAY_CHECKPOINT_PATH,
)

# Either input may be omitted independently. Cursor inputs are unnormalized
# (16, 5) kinematic feature windows, not raw screen coordinates.
cursor_result = scorer.predict(cursor_pair=(baseline_window, current_window))
gameplay_result = scorer.predict(gameplay_rows=bet_records)
both_result = scorer.predict(
    cursor_pair=(baseline_window, current_window),
    gameplay_rows=bet_records,
)
```

Each result contains `minor_score`, `cursor_handoff_score` and
`gameplay_handoff_score`. Unavailable scores are `None`. The gameplay branch
requires 24 complete actions (16 baseline, 8 recent); it does not estimate
absolute age. The cursor facade is stateless and intended for offline scoring:
the existing live inference engine still manages baseline adaptation, alerts
and federated updates.

## Initial evaluation (legacy gameplay checkpoint)

At threshold 0.65 on their respective test sets, the cursor branch reproduces
the original checkpoint's 24/694 normal-adult alerts and 677/702 simulated
adult-to-minor handoff alerts. The initial gameplay branch detects 55/60 simulated
handoff sessions, with 20/450 normal sessions flagged. Its feature subset
performs worse than the original six-feature MLP on the same synthetic split
(57/60 handoffs and 9/450 normal sessions flagged).

The combined evaluator checks that each branch's predictions are unchanged by
the facade. These are separate evaluations, not evidence that joint inference
improves accuracy. Both datasets lack the other modality, and the synthetic
minor/handoff labels do not establish real-world age assurance accuracy.

## Reducing false-positive gameplay alerts

At the original threshold of 0.65, 20 of 450 no-handoff validation sessions
were flagged. At the peak score, these sessions showed an average increase of
0.128 in bet/balance fraction versus 0.034 for unflagged sessions. Their
median longest run above threshold was only two adjacent windows. This suggests
that temporary behaviour changes can produce high scores; it does not establish
that bet fraction alone caused those alerts.

We ranked a fixed grid of thresholds 0.50–0.95 (increment 0.05) and one to
five consecutive windows using validation data only. We required at least the
original detection count and no increase in pre-handoff alerts, then prioritized
fewer false alarms, more detections, and shorter mean delay. The selected
experimental legacy policy was `0.55` for three consecutive windows. We re-evaluated
it on the same held-out synthetic split used for the initial model report.

| Split and policy | No-handoff sessions flagged | Handoffs detected | Pre-handoff alerts | Mean delay (actions) |
| --- | ---: | ---: | ---: | ---: |
| Validation, 0.65 × 1 | 20/450 (4.4%) | 53/60 (88.3%) | 0/60 | 4.89 |
| Validation, 0.55 × 3 | 9/450 (2.0%) | 53/60 (88.3%) | 0/60 | 7.58 |
| Test, 0.65 × 1 | 20/450 (4.4%) | 55/60 (91.7%) | 0/60 | 6.13 |
| Test, 0.55 × 3 | 7/450 (1.6%) | 54/60 (90.0%) | 0/60 | 8.26 |

Training a separate candidate for 15 epochs reduced its best validation BCE
loss from 0.0925 to 0.0904, but the original threshold produced 27/450
false alarms and 2/60 pre-handoff alerts. No policy in the same grid preserved
53 detections with zero pre-handoff alerts for that candidate, so the five-epoch
checkpoint was retained. The improvement above is from alert policy, not from
changing model weights. The cursor branch is unchanged.

`modelVF/inference/gameplay_alert_policy.py` implements the experimental
session-local policy. It resets on low/missing scores or skipped actions.
No production decision uses it yet. Reproduce the original comparison with:

```bash
python -m modelVF.pre_training.evaluate_gameplay --checkpoint modelVF/gameplay_model_legacy.pt --split test --threshold 0.65 --consecutive-windows 1
python -m modelVF.pre_training.evaluate_gameplay --checkpoint modelVF/gameplay_model_legacy.pt --split test --threshold 0.55 --consecutive-windows 3
```

## Improved gameplay model and independent synthetic validation

The additional statistic is the mean of `log(1 + 100 * bet / balance_before)`.
It retains the original mean bet fraction and compresses the influence of
unusually large wager fractions. The baseline, recent and difference vectors
now contain five statistics each (15 inputs total), without additional raw
telemetry or a change to the original 32-unit hidden layer.

Initial experiments compared the original features, log-transformed fractions,
and median-based alternatives with different loss weights and training lengths.
The original validation winner (mean plus log, five epochs, 0.50 × 4) detected
59/60 validation handoffs but just 49/60 on the original test split. It was
not adopted. This highlighted the variance associated with only 60 handoffs
per split.

We then used the original simulator to generate separate synthetic cohorts:

| Role | Generator seed | No-handoff sessions | Handoff sessions |
| --- | ---: | ---: | ---: |
| Additional training only | 101 | 3,000 | 400 |
| Policy/model selection | 102 | 1,500 | 300 |
| New independent test | 103 | 1,500 | 300 |

The original training split was retained. Feature scaling was fitted only on
the combined training data. The original validation split selected the best
checkpoint epoch; the larger seed-102 validation cohort selected an alert
threshold and persistence policy. We compared the original model, the
log-feature model without extra training, and augmented models with normal
and upweighted positive loss. With a maximum of 30/1,500 false normal-session
alerts and two pre-handoff alerts, we selected the unweighted augmented model
and policy `0.35 × 5` before evaluating on seed 103. The original test split
had been used in previous experiments, so results from the new cohort are the
primary comparison.

| Cohort and model | False positives | Handoffs detected | Pre-handoff alerts | Mean delay (actions) |
| --- | ---: | ---: | ---: | ---: |
| Seed 102, legacy | 51/1500 (3.4%) | 268/300 (89.3%) | 2/300 | 7.38 |
| Seed 102, improved | 24/1500 (1.6%) | 284/300 (94.7%) | 2/300 | 8.08 |
| Seed 103, legacy | 46/1500 (3.1%) | 272/300 (90.7%) | 0/300 | 7.52 |
| Seed 103, improved | 22/1500 (1.5%) | 282/300 (94.0%) | 0/300 | 8.02 |
| Original test, legacy | 7/450 (1.6%) | 54/60 (90.0%) | 0/60 | 8.26 |
| Original test, improved | 8/450 (1.8%) | 55/60 (91.7%) | 0/60 | 8.95 |

This is stronger evidence of generalization across simulated participants,
not independent real-world evidence: all cohorts use the same persona model.
The new checkpoint and its policy are experimental defaults for offline
evaluation only. The previous checkpoint remains usable with its original
policy; the CNN model, production inference and federated learning are unchanged.

To reproduce the fresh comparison:

```bash
python -m modelVF.pre_training.evaluate_gameplay --checkpoint modelVF/gameplay_model_legacy.pt --split test --synthetic-seed 103 --threshold 0.55 --consecutive-windows 3
python -m modelVF.pre_training.evaluate_gameplay --split test --synthetic-seed 103
```

## Bounded hyperparameter tuning

We tested four modest training changes using the same 15-feature architecture
and augmented training data. Epoch selection used the original validation
loss; policy selection used independent seeds 102 and 104 (3,000 normal
sessions and 600 handoff sessions combined). The policy search required no
more than 30 normal-session alerts per cohort, no increase in pooled false
or pre-handoff alerts, and no more than one additional action of mean delay.
The existing policy was included as the reference.

| Training variant | Selected policy | Pooled detections | Pooled false positives | Mean delay |
| --- | --- | ---: | ---: | ---: |
| Current (Adam, 5 epochs, LR 0.001) | 0.35 × 5 | 568/600 | 61/3000 | 8.13 |
| Adam, 12 epochs, LR 0.001 (best epoch 9) | 0.60 × 3 | 566/600 | 49/3000 | 6.58 |
| Adam, 10 epochs, LR 0.0005 (best epoch 10) | 0.45 × 5 | 563/600 | 46/3000 | 8.16 |
| Adam, 5 epochs, LR 0.002 | 0.40 × 5 | 569/600 | 59/3000 | 8.10 |
| AdamW, 10 epochs, LR 0.001, decay 0.001 (best epoch 9) | 0.40 × 5 | 567/600 | 55/3000 | 8.11 |

Only the higher learning rate increased the pooled detection count, by one
session. We selected that candidate before evaluating both it and the current
model on a separate seed-105 test cohort:

| Model | Handoff detections | False positives | Pre-handoff alerts | Mean delay |
| --- | ---: | ---: | ---: | ---: |
| Current | 290/300 (96.7%) | 27/1500 (1.8%) | 0/300 | 7.92 |
| Higher learning rate | 290/300 (96.7%) | 28/1500 (1.9%) | 0/300 | 7.88 |

The tuning candidate provided no meaningful independent-test improvement,
so we retained the existing model, training defaults and threshold policy.
Across test seeds 103 and 105, the retained model detects 572/600 (95.3%)
simulated handoffs and flags 49/3000 (1.63%) no-handoff sessions. These remain
synthetic experiments, not real-world performance guarantees.

## Browser gameplay telemetry (experimental)

The two bet-placement buttons in `frontend_ui/src/mines-game.tsx` use
`use-gameplay-telemetry.ts` to record successful bets only while the existing
telemetry session is active and gameplay shadow scoring is advertised by the
server. The independent collector in
`frontend_ui/src/telemetry/gameplay-telemetry.ts` calculates the same 15
unnormalized features as Python. It retains only a bounded baseline summary,
recent derived features, and timing state in memory; it does not transmit or
persist raw wager amounts, balances or click events. Only the derived feature
vector and action index are eligible for transport.

| Measurement | Browser definition |
| --- | --- |
| `gap_s` | Elapsed monotonic time between accepted bets, in seconds |
| Bet fraction | Wager divided by the balance immediately before acceptance |
| `click_ms` | Primary mouse press-to-release duration of the accepted bet button |
| `misclick` | Observed primary mouse press on a bet button released outside that button since the preceding accepted bet |
| Log bet fraction | `log(1 + 100 * bet_fraction)` |

The misclick measurement is only an observable proxy; it cannot determine
whether a release was intentional, and differs from the simulator's assumed
misclick labels. Keyboard, touch, cancelled or otherwise incomplete click
measurements are not imputed. Incomplete bet observations clear the feature
windows. The first accepted bet establishes a timestamp, so the first
possible feature vector is after 25 accepted, mouse-measured bets (24 complete
observations); each later complete bet returns one new vector and its action
index. Session stop, pagehide and unmount clear all collector state.

## Live shadow-mode integration

The server loads the gameplay-only checkpoint through `CombinedScorer` once
at startup. Successful verified session creation advertises
`gameplay_shadow: true` if the compatible checkpoint is available. The browser
then enables the collector and a separate best-effort gameplay transport.
Its request contains a derived 15-value vector and action index, tied to the
existing telemetry session by an HMAC over the exact serialized payload.
Requests are sequential, bounded in memory and independently timed out; they
are not retried and do not interfere with the cursor queue on failure.

`POST /api/telemetry/gameplay` validates the session, signed sample, feature
schema and action order, then calls the gameplay branch of `CombinedScorer`.
`GameplayShadowSession` holds only the latest prediction, action index and
persistence-policy state. The response contains the mode (`shadow`), action
index, `gameplay_handoff_score` and `shadow_alert`. The frontend hook exposes
the last received result for diagnostics. Session termination clears the
monitor and cancels pending browser requests. The existing CNN remains the
only model used for live access control and federated updates.

The gameplay feature vector contains behavioral information, even though it
excludes raw wagers and balances. This implementation is an experimental demo,
not a claim of privacy-preserving browser-only inference or validated age
assurance. It is not appropriate to combine the scores operationally until
paired live data and an intervention policy have been validated.

Set `GAMEPLAY_SHADOW_ENABLED=0` before launching Flask to disable the optional
branch. The existing cursor monitoring continues. A missing or incompatible
gameplay checkpoint also automatically disables the branch without preventing
startup.

Run the frontend collector tests with Node 22.18+ (native TypeScript support):

```bash
cd frontend_ui
npm run test:telemetry
```

## Integration build and smoke test

From the repository root, using a Python environment with the project's
dependencies installed:

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s modelVF/tests -v
cd frontend_ui
npm ci
npm run test:telemetry
npm run build
```

Run `python app.py` from the repository root and `npm run dev` from
`frontend_ui` in separate terminals. Complete the existing verification flow,
then inspect the gameplay request responses in the browser's Network panel
after at least 25 valid mouse-measured bets. A gameplay shadow alert must not
lock the game; existing cursor decisions still apply. The Flask integration
test covers verified session creation, both inference paths and session
termination, and is skipped explicitly when Flask or its runtime dependencies
are missing. The cross-language test covers the actual browser collector and
transport with a standard Node HMAC signer, and the actual Python checkpoint,
without requiring Flask or browser dependencies. A second cross-process test
exercises 47 consecutive windows with bidirectional request/response handling
and real model scores, verifies agreement with direct Python inference, and
checks that cursor/FL state is unaffected and shadow state is cleared at the
end. It uses IPC instead of HTTP, so it does not substitute for the Flask
session-lifecycle test or a real browser smoke test.

`test_application_integration.py` additionally runs the actual Flask routes
from verification-session creation and proof issuance through session end,
with the physical document scanner mocked at its boundary. It uses the
actual frontend signing implementation and sends the 47 derived feature
windows through Flask. The same held-out cursor trajectory is run with
gameplay scoring enabled and disabled; cursor decisions must be identical.
The real federated Flask endpoints are exercised via an in-process transport
and a temporary checkpoint, including a DP/FedAvg update. The original
CNN checkpoint hash must remain unchanged. This regression test does not
replace a manual browser and physical document scan smoke test.
