# config.py
"""
Configuration constants for the ZKP Age Verification system.
"""

import os

# Minimum age for casino and online-casino play in each province/territory.
PROVINCE_LEGAL_AGE = {
    "AB": 18, "MB": 18, "QC": 18,
    "BC": 19, "NB": 19, "NL": 19, "NS": 19, "NT": 19,
    "NU": 19, "ON": 19, "PE": 19, "SK": 19, "YT": 19,
}

# Province whose rules this deployment enforces. This is the operator's
# licensing jurisdiction, not the province printed on the player's licence,
# so no extra personal data is read to choose the threshold.
OPERATOR_PROVINCE = os.environ.get("OPERATOR_PROVINCE", "ON").strip().upper()
if OPERATOR_PROVINCE not in PROVINCE_LEGAL_AGE:
    raise ValueError(
        f"Unknown OPERATOR_PROVINCE {OPERATOR_PROVINCE!r}; "
        f"use one of {', '.join(sorted(PROVINCE_LEGAL_AGE))}."
    )

# Minimum age required to generate a valid proof
LEGAL_AGE = PROVINCE_LEGAL_AGE[OPERATOR_PROVINCE]

# Toggle for wrapping the cryptographic proof in a standard W3C Verifiable Credential JSON format
USE_W3C_VC = True

# How long an issued credential stays valid (W3C VC "expirationDate").
CREDENTIAL_TTL_SECONDS = 30 * 60

# Long-lived issuer signing key. Created on first run and never committed
# (zkp/keys/ is in .gitignore). ZKP_ISSUER_PRIVATE_KEY_PEM overrides the file.
ISSUER_KEY_PATH = os.environ.get(
    "ZKP_ISSUER_KEY_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "keys", "issuer_private.pem"),
)

# The desktop scanner's 'D' mock-scan shortcut is only bound when this is set.
DESKTOP_DEV_OVERRIDE = os.environ.get("ZKP_DEV_OVERRIDE") == "1"

# --- New Identity UI Configurations ---
# 1/4 column background color (Hex code)
UI_SIDEBAR_COLOR = "#2C3E50"

# Text to display on the 1/4 column
UI_SIDEBAR_TEXT = (
    "CANADIAN DRIVER'S LICENSE SCANNER\n\n"
    "1. Hold the BACK of your license (the large barcode) to the camera.\n"
    "2. Press 'SPACE' to scan.\n\n"
    "Only your date of birth is read. Nothing is saved."
)