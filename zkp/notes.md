# zkp/ — age credential module

This folder reads a date of birth from the back of a Canadian driver's licence and issues a signed "19+" credential. It is used by `app.py`; nothing here stores personal data.

## Files

| File | What it does |
|---|---|
| `config.py` | Legal age per province, credential lifetime, issuer key location, desktop-scanner settings |
| `zkp_util.py` | Issuer key, nonce, age check, signing, W3C credential format, verification |
| `user_identaty_util.py` | Reads the PDF417 barcode from a photo (web) or a webcam (desktop) and returns the date of birth |
| `tests/` | Unit tests (`zkp_util_test.py`, `user_identaty_util_test.py`) |
| `keys/` | Issuer keypair, created on first run. **Never commit this folder** (add `zkp/keys/` to `.gitignore`) |

## Configuration (`config.py`)

| Setting | Default | Purpose |
|---|---|---|
| `OPERATOR_PROVINCE` (environment variable) | `ON` | Province whose law the deployment enforces. AB, MB and QC use 18; all others use 19. An unknown code stops start-up |
| `LEGAL_AGE` | from the province table | Age threshold and claim name (`age_verified_19_plus`) |
| `USE_W3C_VC` | `True` | Return a W3C Verifiable Credential instead of a raw hex signature |
| `CREDENTIAL_TTL_SECONDS` | 1800 | How long a credential stays valid (`expirationDate`) |
| `ZKP_ISSUER_KEY_PATH` / `ZKP_ISSUER_PRIVATE_KEY_PEM` (environment variables) | `zkp/keys/issuer_private.pem` | Where the issuer key lives, or the key itself from a secret store |
| `ZKP_DEV_OVERRIDE` (environment variable) | off | Set to `1` to enable the desktop scanner's `D` mock-scan key |

## `zkp_util.py`

- `load_or_create_issuer_key(key_path=None)` returns `(private_pem, public_pem)`. It creates the key on first run (file mode 600) and also writes `issuer_public.pem` for anyone who needs to verify credentials. Every credential is signed with this one key.
- `generate_keypair()` makes a throwaway keypair (used by the tests and to create the issuer key).
- `generate_secure_nonce()` returns a random hex challenge.
- `create_zkp(user_id, dob, nonce, private_key_pem)` returns `None` if the person is under `LEGAL_AGE`. Otherwise it signs `"{user_id}:age_verified_{LEGAL_AGE}_plus:{nonce}:exp={expirationDate}"` and returns the credential. The expiry is inside the signed message, so it cannot be edited.
- `check_zkp(user_id, nonce, credential, public_key_pem)` checks the signature and the expiry. Always pass the **issuer's** public key, never the key embedded in the credential.

The credential contains only the "19+" claim, a random subject ID, issue and expiry times, the nonce (`proof.challenge`) and the signature. Strictly, this is a signed attestation rather than a cryptographic zero-knowledge proof.

## `user_identaty_util.py`

- `extract_identity_from_image(image_bytes)` is what the website uses. It reads the photo in memory, finds the PDF417 barcode (with contrast, crop and tilt retries), and returns `{"status": "supported", "identity": {"birth_date": "YYYY-MM-DD"}}` or a status of `not_found`, `wrong_barcode` or `unsupported`. **Only the date of birth is read.**
- `_parse_aamva_barcode(text, include_names=True)` reads AAMVA fields one line at a time, so a value cannot run into the next field and `DAC` inside a name like `DACOSTA` is not taken as a field. Pass `include_names=False` to read only the date of birth.
- `get_identaty("drivers_licance")` is the old desktop webcam scanner. It is not used by the website. It captures only the back of the card and returns only the date of birth.

Dependencies: `cryptography`, `Pillow` and `zxing-cpp` (in the project's `requirements.txt`). The desktop scanner also needs `opencv-python`.

## Tests

From the project root:

```bash
python -m unittest zkp.tests.zkp_util_test zkp.tests.user_identaty_util_test -v
```

`full_startup.py` runs these automatically and writes the output to `logs/tests.log`.