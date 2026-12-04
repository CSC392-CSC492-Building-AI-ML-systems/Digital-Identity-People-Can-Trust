"""Settings for the app server and the owner-profile model.

The cursor CNN, federated learning and their settings are archived in
``old code/cnn`` (its full ``configs.py`` is kept there).
"""

from pathlib import Path

# --- Paths ---
PROJECT_ROOT_DIR = Path(__file__).resolve().parents[1]
MODEL_VF_DIR = Path(__file__).resolve().parent

# --- Owner-profile handoff detector (modelVF/inference/owner_profile.py) ---
# Alert threshold on the session score, calibrated by evaluate_owner_profile on the
# cross-validation folds at a 2% adult false-alarm budget.
OWNER_ALERT_THRESHOLD = 5.2887922661907565
# "Other players" profiles (no identities), built by build_owner_population.py.
OWNER_POPULATION_PATH = MODEL_VF_DIR / "owner_population.json"
# Live demo: the first bets of a session (and the clicks around them) stand in for
# the owner's stored visits, since the app keeps nothing between sessions yet.
OWNER_ENROLMENT_BETS = 5

# --- Application Server Defaults ---
APP_SERVER_PORT = 5432
VERIFICATION_TTL_SECONDS = 10 * 60
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
ALLOWED_DOC_MIMETYPES = ("image/jpeg", "image/png", "image/webp")
FINISHED_VERIFICATION_STATUSES = ("processing", "verified", "underage")
