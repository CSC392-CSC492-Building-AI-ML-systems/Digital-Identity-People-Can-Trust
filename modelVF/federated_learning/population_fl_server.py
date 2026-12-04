"""Population FL microservice for the owner-profile detector.

Serves the current population (+ fixed threshold) and accepts privatized
session profile summaries. Bind to localhost unless behind a proxy.

Usage::

    python modelVF/federated_learning/population_fl_server.py
"""

from pathlib import Path
import sys
from flask import Flask, request, jsonify

_MODEL_VF_DIR = str(Path(__file__).resolve().parents[1])
_FED_DIR = str(Path(__file__).resolve().parent)
_PROJECT_ROOT = str(Path(__file__).resolve().parents[2])
for _p in (_PROJECT_ROOT, _MODEL_VF_DIR, _FED_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    from modelVF import configs as cfg
    from modelVF.federated_learning.population_fl import PopulationAggregator
except ImportError:
    import configs as cfg
    from population_fl import PopulationAggregator

fl_app = Flask(__name__)
AGGREGATOR = PopulationAggregator()


@fl_app.route(cfg.FL_MODEL_ENDPOINT, methods=["GET"])
def get_global_population():
    """Return population profiles, threshold, and federated round number."""
    return jsonify(AGGREGATOR.get_global_payload()), 200


@fl_app.route(cfg.FL_SUBMIT_ENDPOINT, methods=["POST"])
def submit_population_update():
    """Accept a privatized owner-profile summary from a finished normal session."""
    data = request.get_json(silent=True) or {}
    raw_profile = data.get("profile")
    if not raw_profile or not isinstance(raw_profile, dict):
        return jsonify({"error": "Missing or invalid profile payload."}), 400
    try:
        result = AGGREGATOR.submit_profile(raw_profile, max_score=data.get("max_score"))
    except (ValueError, TypeError) as exc:
        return jsonify({"error": f"Rejected profile: {exc}"}), 400
    return jsonify(result), 200


if __name__ == "__main__":
    fl_app.run(host=cfg.FL_SERVER_HOST, port=cfg.FL_SERVER_PORT, debug=False, threaded=True)
