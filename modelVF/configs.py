"""Centralized configuration for all constants, paths, thresholds, and hyperparameters.

Every filesystem path, dataset filename, kinematic bound, model dimension,
differential privacy hyperparameter, federated learning setting, and server port
is defined here so modules avoid scattered magic values.
"""

import math
from pathlib import Path

# --- Directory & File Paths ---
PROJECT_ROOT_DIR = Path(__file__).resolve().parents[1]
MODEL_VF_DIR = Path(__file__).resolve().parent
PRE_TRAINING_DIR = MODEL_VF_DIR / "pre_training"
INFERENCE_DIR = MODEL_VF_DIR / "inference"
FEDERATED_DIR = MODEL_VF_DIR / "federated_learning"
PRETRAINING_LOGS_DIR = MODEL_VF_DIR / "pre_training_logs"

# Dataset folder located at <project_root>/the-attentive-cursor-dataset-master
TACD_DATASET_DIRNAME = "the-attentive-cursor-dataset-master"
DEFAULT_TACD_DIR = PROJECT_ROOT_DIR / TACD_DATASET_DIRNAME
TACD_LOGS_SUBDIR = "logs"
TACD_LOGS_DIR = DEFAULT_TACD_DIR / TACD_LOGS_SUBDIR
TACD_PARTICIPANTS_FILENAME = "participants.tsv"
TACD_PARTICIPANTS_PATH = DEFAULT_TACD_DIR / TACD_PARTICIPANTS_FILENAME
TACD_GROUNDTRUTH_FILENAME = "groundtruth.tsv"
TACD_GROUNDTRUTH_PATH = DEFAULT_TACD_DIR / TACD_GROUNDTRUTH_FILENAME
TACD_CSV_EXTENSION = ".csv"
TACD_XML_EXTENSION = ".xml"

# Output of the original TACD pretraining pipeline (train.py / run_all_pretraining.py).
DEFAULT_CHECKPOINT_PATH = MODEL_VF_DIR / "network_model.pt"
# Live cursor CNN used by the app and the FL server: same architecture, trained on the
# Mines repeat-visit data with train_mines_cnn.py (--resplit-seed 7).
CURSOR_CHECKPOINT_PATH = MODEL_VF_DIR / "network_model_mines_owner.pt"
MODEL_TYPE_NAME = "dual_1d_cnn"

# --- Pretraining Log File Paths ---
PREPROCESS_LOG_FILENAME = "step1_preprocess_tacd.log"
AUGMENT_LOG_FILENAME = "step2_augment_minors.log"
DATASET_LOG_FILENAME = "step3_dataset_splits.log"
TRAIN_LOG_FILENAME = "step4_train_model.log"
EVALUATE_LOG_FILENAME = "step5_evaluate_model.log"
PIPELINE_LOG_FILENAME = "step0_pipeline_runner.log"

PREPROCESS_LOG_PATH = PRETRAINING_LOGS_DIR / PREPROCESS_LOG_FILENAME
AUGMENT_LOG_PATH = PRETRAINING_LOGS_DIR / AUGMENT_LOG_FILENAME
DATASET_LOG_PATH = PRETRAINING_LOGS_DIR / DATASET_LOG_FILENAME
TRAIN_LOG_PATH = PRETRAINING_LOGS_DIR / TRAIN_LOG_FILENAME
EVALUATE_LOG_PATH = PRETRAINING_LOGS_DIR / EVALUATE_LOG_FILENAME
PIPELINE_LOG_PATH = PRETRAINING_LOGS_DIR / PIPELINE_LOG_FILENAME

# --- Default Viewport & Coordinate Normalization ---
DEFAULT_VIEWPORT_WIDTH = 1366
DEFAULT_VIEWPORT_HEIGHT = 768
CANVAS_NORM_WIDTH = 1920.0
CANVAS_NORM_HEIGHT = 1080.0
MAX_VELOCITY_PX_MS = 50.0
MAX_DELTA_T_MS = 5000.0
MIN_SYNTH_DT_MS = 2.0
MIN_SYNTH_COORD_PX = 1.0

VALID_MOUSE_EVENTS = ("mousemove", "mousedown", "mouseup", "click", "dblclick")
CSV_DELIMITER = " "
TSV_DELIMITER = "\t"
NA_AGE_VALUE = "na"
SENIOR_AGE_BIN_THRESHOLD = 8  # TACD Bins 8 (60-65) and 9 (66+)

# --- Kinematic Windowing ---
WINDOW_SIZE = 16
STRIDE = 4
MIN_SESSION_WINDOWS = 2
MIN_TRAJECTORY_EVENTS = 10

# Gameplay MLP settings were archived with the model in old code/legacy (see its README).

# --- Dataset Splits & Fallback Simulation ---
TRAIN_SPLIT_RATIO = 0.70
VAL_SPLIT_RATIO = 0.85
MIN_REAL_SESSIONS_BEFORE_FALLBACK = 10
FALLBACK_SESSION_COUNT = 60
FALLBACK_EVENT_COUNT = 350
FALLBACK_START_X = 500.0
FALLBACK_START_Y = 500.0
FALLBACK_START_TS = 1000000.0
FALLBACK_AGE_BINS = (1, 2, 3, 4, 5, 6, 7, 8, 9)
FALLBACK_SENIOR_SPEED_SCALE = 0.55
FALLBACK_ADULT_SPEED_SCALE = 1.0

# --- Biomechanical Minor Perturbation Profiles ---
MINOR_PROFILE_YOUNG = "minor_13_15"
MINOR_PROFILE_OLDER = "minor_16_18"

MINOR_YOUNG_SPEED_RANGE = (1.15, 1.35)
MINOR_YOUNG_JITTER_RANGE = (3.5, 6.5)
MINOR_YOUNG_OVERSHOOT_RANGE = (0.22, 0.38)
MINOR_YOUNG_PAUSE_NOISE = 0.45

MINOR_OLDER_SPEED_RANGE = (1.08, 1.22)
MINOR_OLDER_JITTER_RANGE = (2.0, 4.0)
MINOR_OLDER_OVERSHOOT_RANGE = (0.12, 0.25)
MINOR_OLDER_PAUSE_NOISE = 0.30

MINOR_OVERSHOOT_PHASE_GAIN = 0.7
SYNTH_MINOR_NOISE_STD = 0.65
SYNTH_MINOR_VEL_MULT = 1.25
SYNTH_MINOR_ACC_MULT = 1.40
SYNTH_MINOR_JERK_MULT = 1.60
ADULT_HANDOFF_WINDOW_SLICE = slice(1, 3)

# --- Model Architecture (Dual-Head 1D-CNN) ---
IN_CHANNELS = 5          # (velocity, acceleration, jerk, angle, log_dt)
EMBEDDING_DIM = 32
CONV1_OUT_CHANNELS = 32
CONV1_KERNEL_SIZE = 5
CONV1_PADDING = 2
CONV1_GROUPS = 4

CONV2_OUT_CHANNELS = 64
CONV2_KERNEL_SIZE = 3
CONV2_PADDING = 1
CONV2_GROUPS = 8

DROPOUT_RATE = 0.25
MINOR_HEAD_HIDDEN_DIM = 16
HANDOFF_HEAD_HIDDEN_DIM = 32

# --- Training & Evaluation Defaults ---
DEFAULT_EPOCHS = 25
DEFAULT_BATCH_SIZE = 64
DEFAULT_LEARNING_RATE = 0.001
DEFAULT_WEIGHT_DECAY = 1e-3
DEFAULT_SEED = 0
DEFAULT_EVAL_THRESHOLD = 0.65
DEFAULT_EVAL_SPLIT = "test"

# --- Live Inference, Drift Adaptation & Alert Policy ---
# Tuned for CURSOR_CHECKPOINT_PATH by cross-validation on the Mines data (old code/legacy/crossval_mines,
# adult false-alarm budget 3%). The TACD model used 0.65 / 0.70 / 2.
MINOR_ALERT_THRESHOLD = 0.85
HANDOFF_ALERT_THRESHOLD = 0.85
MAX_ALERT_STRIKES = 3
BASELINE_EMA_ALPHA = 0.05

# --- Owner-profile handoff detector (modelVF/inference/owner_profile.py) ---
# Alert threshold on the session score, calibrated by evaluate_owner_profile on the
# cross-validation folds at a 2% adult false-alarm budget.
OWNER_ALERT_THRESHOLD = 5.2887922661907565
# The device-side monitor qualifies an initial visit after this many bets.
OWNER_ENROLMENT_BETS = 5
# "Other players" profiles (no identities), built by build_owner_population.py.
OWNER_POPULATION_PATH = MODEL_VF_DIR / "owner_population.json"
# Learned population from population-FL rounds (does not overwrite the team base file).
OWNER_POPULATION_FL_PATH = MODEL_VF_DIR / "owner_population_fl.json"
DP_FLUSH_WINDOW_INTERVAL = 4

# --- Population Federated Learning (owner-profile summaries, not CNN weights) ---
# Normal sessions submit a clipped+noised profile; the FL server blends them into
# OWNER_POPULATION_FL_PATH. Threshold FL is intentionally not enabled yet.
FL_POPULATION_ROUND_SIZE = 5  # use 20–50 for stricter demos; 5 keeps local smoke easy
FL_POPULATION_BLEND = 0.35  # weight of new cluster mean vs existing slot
FL_POPULATION_NOISE_STD = 0.05  # Gaussian noise on log-space centre/spread
FL_POPULATION_COUNT_VALUE = 1  # drop real counts; store a constant after privatize
# Clip ranges are in the same log units as owner_profile measurements.
FL_PROFILE_CLIP = {
    "hold": (math.log(20.0), math.log(2000.0)),
    "approach_tile": (math.log(50.0), math.log(30000.0)),
    "approach_bet-amount": (math.log(50.0), math.log(30000.0)),
    "approach_place-bet": (math.log(50.0), math.log(30000.0)),
    "approach_cash-out": (math.log(50.0), math.log(30000.0)),
    "approach_play-again": (math.log(50.0), math.log(30000.0)),
    "wager": (-8.0, 0.0),
}

# --- Local Differential Privacy (DP-SGD) ---
DP_LOCAL_LR = 0.0005
DP_MAX_GRAD_NORM = 1.0
DP_NOISE_MULTIPLIER = 1.1
DP_VERIFIED_MINOR_LABEL = 0.0
DP_VERIFIED_HANDOFF_LABEL = 0.0
DP_ANCHOR_MINOR_LABEL = 1.0
DP_ANCHOR_HANDOFF_LABEL = 1.0

# --- Federated Learning Microservice (FedAvg) ---
FL_SERVER_HOST = "127.0.0.1"
FL_SERVER_PORT = 5433
FL_SERVER_URL = f"http://{FL_SERVER_HOST}:{FL_SERVER_PORT}"
FL_MODEL_ENDPOINT = "/api/fl/model"
FL_SUBMIT_ENDPOINT = "/api/fl/submit"
FL_REQUEST_TIMEOUT_GET = 1.5
FL_REQUEST_TIMEOUT_POST = 2.0
FL_AGGREGATION_ROUND_SIZE = 5

# --- Application Server Defaults ---
APP_SERVER_PORT = 5432
VERIFICATION_TTL_SECONDS = 10 * 60
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
ALLOWED_DOC_MIMETYPES = ("image/jpeg", "image/png", "image/webp")
FINISHED_VERIFICATION_STATUSES = ("processing", "verified", "underage")
IDENTITY_DOC_TYPE = "drivers_licance"

# ---------------------------------------------------------------------------
# Literature-grounded trajectory synthesis (pre_training/augment_minors.py)
# Append this block to modelVF/configs.py, after MINOR_PROFILE_YOUNG and
# MINOR_PROFILE_OLDER are defined.
# ---------------------------------------------------------------------------

# Sanchez et al. (2025), PeerJ 13:e19433, ISO 9241-411 tablet pointing task,
# dominant hand. Throughput (bits/s) as (mean, SD) and error rate (fraction).
SYNTH_ADULT_THROUGHPUT = (6.46, 1.05)                 # adults 21-24 years
SYNTH_ADULT_ERROR_RATE = 0.0681
# Profiles are your two teen groups. The study measured adolescents aged
# 14-15 (5.88 +/- 0.64 bits/s, 5.06 % errors) and adults aged 21-24; it has no
# 16-18 group, so that profile is linearly interpolated by age between the two
# group means (14.5 and 22.5 years) at age 17 (an assumption). Neither teen
# group misses more often than adults, so neither gets extra endpoint error.
SYNTH_GROUP_THROUGHPUT = {
    MINOR_PROFILE_YOUNG: (5.88, 0.64),                # 13-15: measured at 14-15
    MINOR_PROFILE_OLDER: (6.06, 0.77),                # 16-18: interpolated
}
SYNTH_GROUP_ERROR_RATE = {
    MINOR_PROFILE_YOUNG: 0.0506,
    MINOR_PROFILE_OLDER: 0.0561,
}
# Mean index of difficulty of the study's four conditions (2.41, 3.41, 4.00,
# 5.00 bits). Assumption: everyday cursor movements behave like this
# mid-difficulty task, which fixes the implied target width per movement.
SYNTH_TASK_MEAN_ID_BITS = 3.705

# Hernandez et al. (2012), Clin Biomech 27(9):910-916, Table 1: overall
# movement speed (cm/s) of young vs older women, averaged over the with- and
# without-hand-support conditions, and the reported 43 % increase in
# secondary (corrective) submovements in older adults.
SYNTH_SENIOR_YOUNG_SPEED = (16.5, 5.0)
SYNTH_SENIOR_OLDER_SPEED = (9.5, 3.0)
SYNTH_SENIOR_EXTRA_CORRECTION_FRACTION = 0.43

# Velocity-threshold movement segmentation: onset/offset at 10 % of peak
# speed (Hernandez et al., 2012; reviewed in Jackson et al., 2023, Front
# Rehabil Sci 4:1130847). The floor and gap are engineering assumptions.
SYNTH_ONSET_FRACTION_OF_PEAK = 0.10
SYNTH_MOVE_SPEED_FLOOR_PX_MS = 0.02
SYNTH_MAX_STEP_GAP_MS = 1000.0

SYNTH_MAX_CORRECTIONS = 3           # cap on corrective submovements per movement
SYNTH_SPEED_Z_CLIP = 2.5            # clip for the source adult's speed z-score
SYNTH_DENSE_STEP_MS = 10.0          # resolution of synthesised correction paths

# Must equal SAMPLE_INTERVAL_MS in frontend_ui/src/telemetry/sampler.ts, so
# synthetic streams are sampled exactly like live telemetry.
SYNTH_SAMPLE_INTERVAL_MS = 150.0

# Adult-labelled control profiles generated through the same pipeline.
SYNTH_PROFILE_SENIOR = "senior_like"
SYNTH_PROFILE_ADULT_CONTROL = "processed_adult"
